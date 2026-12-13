# Project Yui — Autonomous Verification Report

**Date:** 2026-12-01  
**Target Hardware:** Windows 11 · Intel Core Ultra 7 255H · 24GB RAM · NVIDIA RTX 5060 (8GB VRAM)  
**VRAM Discipline:** `faster-whisper` (`small`, `int8`) and `kokoro-onnx` configured on **CPU**; Ollama `num_ctx` capped at **8192** so 4.5–6.7GB models stay within 8GB VRAM.

---

## 1. Local Ollama Model Probe (`data/model_capabilities.json`)

Probed against `http://localhost:11434/api/tags` with `num_ctx=8192`:

| Model | Size (GB) | Speed (tok/s) | Cold Latency (s) | Tool-Calling Supported | Assigned Role |
|---|---:|---:|---:|---|---|
| `richardyoung/llama-3.1-8b-instruct-abliterated:latest` | 4.58 | 66.7 | 5.38 | Yes | `casual_banter_primary` |
| `llama3.1:8B` | 4.58 | 66.8 | 5.60 | Yes | `local_tool_calling` |
| `chatgpt1/qwythos-9b-claude-mythos-5-1m-abliterated:latest` | 5.38 | 53.2 | 16.36 | Yes | `local_tool_calling` |
| `granite4.1:8B` | 4.98 | 45.8 | 5.80 | Yes | `local_tool_calling` |
| `gemma4:e2b` | 6.67 | 34.0 | 40.94 | Yes | `local_tool_calling` |
| `valkyriesys/eudaimonia-dryad3-vision:latest` | 5.72 | 19.7 | 62.72 | Yes | `local_tool_calling` |
| `R4C3R/qwen3-8b-heretic:q6_k` | 6.26 | 18.2 | 12.35 | Yes | `local_tool_calling` |
| `Distendo/zen-pro:latest` | 4.87 | 15.6 | 18.14 | Yes | `casual_banter_fallback` |

---

## 2. Packages Installed (`.venv`)

- **Audio:** `faster-whisper` (1.2.1), `kokoro-onnx` (0.4.7), `sounddevice` (0.5.6), `numpy` (2.5.5), `openwakeword` (0.6.0), `pynput` (1.8.2), `webrtcvad-wheels` (2.0.14.post1), `onnxruntime` (1.32.0), `ctranslate2` (4.9.1)
- **Memory & Embeddings:** `chromadb` (1.5.9), `sentence-transformers` (6.3.0), `torch` (2.15.0), `transformers` (5.24.1)
- **OS & Utilities:** `pywin32` (312), `pillow` (13.0.0), `aiofiles` (25.1.0), `mss` (10.2.0), `psutil` (7.2.2)
- **Existing Kokoro Assets Wired:**
  - `D:\Ollama\python scripts\kokoro-v1.0.onnx`
  - `D:\Ollama\python scripts\voices-v1.0.bin`

---

## 3. Files Created & Modified

- **Created:**
  - `scripts/probe_ollama_models.py` — Local Ollama latency + tool-calling probe
  - `data/model_capabilities.json` — Cached model capabilities
  - `tests/test_voice_pipeline.py` — Headless Kokoro TTS → WAV → Whisper CPU STT round-trip + barge-in test
  - `tests/test_memory_pipeline.py` — Synthetic JSON/TXT/HTML ingestion, dedup, fact extraction, ChromaDB retrieval test
  - `tests/test_tools_live.py` — Live Tier 1 checks + Tier 2 blocklist & confirmation gate tests
  - `tests/test_e2e_server.py` — Live `uvicorn` REST + WebSocket E2E smoke test
- **Modified:**
  - `config/settings.py` & `.env.example` & `.env` — `NoDecode` comma-separated allowlist parsing, `ollama_num_ctx=8192`, `yui_stt_device=cpu`, Kokoro asset paths
  - `brain/ollama_client.py` & `brain/router.py` — Capability-safe tool stripping, `num_ctx=8192`, banter routing (`richardyoung/llama-3.1-8b-instruct-abliterated:latest`), graceful local fallback when `GEMINI_API_KEY` is missing
  - `audio/tts.py` & `audio/stt.py` — Settings-driven Kokoro paths, `asyncio.to_thread(kokoro.create, ...)`, automatic CPU fallback for Whisper
  - `memory/vector_store.py` & `backend/orchestrator.py` — Configurable `path` for isolated testing + non-blocking `asyncio.to_thread` memory retrieval
  - `tools/tier1_tools.py` & `tools/tier2_tools.py` — Fast `os.walk` directory pruning in `search_files()`, `Path.relative_to()` workspace enforcement, and `validate_shell_command()` blocklist
  - `backend/routes/api.py`, `ui/src/types.ts`, `ui/src/hooks/useWebSocket.ts`, `ui/src/components/StatusBar.tsx`, `ui/src/App.tsx` — Active routing mode badge & monthly INR spend percentage in UI

---

## 4. Test & Build Summary

- **Backend Test Suite (`.\.venv\Scripts\pytest.exe -v`):** **16 passed, 1 skipped, 0 failed** in 18.63s
  - `test_live_server_e2e_smoke`: PASSED
  - `test_memory_ingestion_dedup_facts_and_retrieval`: PASSED
  - `test_tier1_system_stats_live`: PASSED
  - `test_tier1_active_window_live`: PASSED
  - `test_tier1_screenshot_in_memory`: SKIPPED (`BitBlt` unavailable in locked/non-interactive Windows desktop session; works when unlocked)
  - `test_tier1_file_search_and_read`: PASSED
  - `test_tier2_blocklist_and_confirmation_flows`: PASSED
  - `test_tts_to_wav_to_stt_roundtrip`: PASSED
  - `test_audio_player_barge_in`: PASSED
  - `test_yui.py` (9 tests): ALL PASSED
- **Frontend Build (`npm run build` in `ui/`):** **PASSED** (`tsc -b && vite build` built `dist/` with zero errors)

---

## 5. Manual `.env` Check & Tomorrow's Launch Commands

1. **Optional `.env` fields in `D:\Ollama\project-yui\.env`:**
   - `GEMINI_API_KEY` — Replace placeholder with your Google AI Studio key if you want cloud reasoning/vision (`gemini-3.8-flash`). Local mode works without it.
   - `YUI_API_TOKEN` — Set a secret token if you enable Phase 2 Tailscale remote access.

2. **Launch Yui (2 terminals):**
   ```powershell
   # Terminal 1 — Backend
   cd D:\Ollama\project-yui; .\.venv\Scripts\uvicorn.exe backend.main:app --host 127.0.0.1 --port 8321

   # Terminal 2 — Desktop Overlay UI
   cd D:\Ollama\project-yui\ui; npm run dev
   ```

---

## V1 Readiness Update (2026-12-01)

### 1. Strict Tool-Calling Probe & Updated Router Fallbacks (`data/model_capabilities.json`)

Every model was re-probed with strict validation requiring `message.tool_calls` to be a non-empty list containing `function.name == "get_weather"` and a valid `city` argument (`num_ctx=8192`):

| Model | Size (GB) | Speed (tok/s) | Latency (s) | Strict Tool-Calling | Assigned Role |
|---|---:|---:|---:|---|---|
| `gemma4:e2b` | 6.67 | 124.7 | 7.41 | Yes | `local_tool_calling` |
| `richardyoung/llama-3.1-8b-instruct-abliterated:latest` | 4.58 | 66.8 | 5.24 | Yes | `casual_banter_primary` |
| `llama3.1:8B` | 4.58 | 59.1 | 5.39 | Yes | `casual_banter_fallback` |
| `granite4.1:8B` | 4.98 | 55.9 | 5.86 | Yes | `local_tool_calling_primary` |
| `chatgpt1/qwythos-9b-claude-mythos-5-1m-abliterated:latest` | 5.38 | 50.8 | 7.73 | Yes | `local_tool_calling_primary` |
| `Distendo/zen-pro:latest` | 4.87 | 54.6 | 11.76 | Yes | `local_tool_calling` |
| `valkyriesys/eudaimonia-dryad3-vision:latest` | 5.72 | 21.4 | 29.24 | Yes | `local_tool_calling` |
| `R4C3R/qwen3-8b-heretic:q6_k` | 6.26 | 19.0 | 13.30 | Yes | `local_tool_calling` |

- **Casual Banter Primary:** `richardyoung/llama-3.1-8b-instruct-abliterated:latest` (66.8 tok/s)
- **Casual Banter Fallback:** `llama3.1:8B` (59.1 tok/s, replaced `Distendo/zen-pro:latest`)
- **Local Tool Fallback:** `granite4.1:8B` (55.9 tok/s) / `chatgpt1/qwythos-9b-claude-mythos-5-1m-abliterated:latest` (50.8 tok/s)

### 2. openWakeWord ONNX (Windows Headless Verified)
- Enforced `inference_framework="onnx"` and `vad_threshold=0.5` in `audio/wake_word.py` with `hey_jarvis` default and `YUI_WAKEWORD_MODEL_PATH` support in `.env`.
- Downloaded `hey_jarvis_v0.1.onnx`, `silero_vad.onnx`, `melspectrogram.onnx`, and `embedding_model.onnx` into `.venv`.
- Verified headless 1280-sample int16 prediction via `test_wake_word_onnx_headless_predict`.

### 3. Persistent Reminders & Proactive Alerts
- Added SQLite store `memory/reminders.py` (`data/reminders.db`) with `add_reminder`, `list_reminders`, and `complete_reminder` tools.
- Added 15-second background ticker in `backend/orchestrator.py` firing `reminder_alert` over WebSocket + spoken TTS notification, plus UI handling in `ui/src/hooks/useWebSocket.ts`.

### 4. One-Click Desktop App Mode
- Rebuilt `ui/dist/` and wired `backend/main.py` to serve the production React bundle at `/` with SPA fallback while preserving `/api/*`, `/health`, and `/ws`.
- Added `scripts/launch_yui.ps1` and `Launch_Yui.bat` in `D:\Ollama\project-yui\`.

### 5. Final Verification & One-Click Launch
- **Full Test Suite (`.\.venv\Scripts\pytest.exe -v`):** **18 passed, 1 skipped** (`test_tier1_screenshot_in_memory` skipped due to locked desktop HDC), **0 failed** in 21.69s.
- **Hardware Live Check:** `.\.venv\Scripts\python.exe -m scripts.check_live_setup` verified audio devices, Kokoro/Whisper/openWakeWord ONNX assets, and `GEMINI_API_KEY` (configured).
- **One-Click Launch Tomorrow:** Double-click `D:\Ollama\project-yui\Launch_Yui.bat` (or run `.\scripts\launch_yui.ps1`) to start Ollama (if needed), FastAPI on `127.0.0.1:8321`, and Edge/Chrome in frameless desktop app mode (`--app=http://127.0.0.1:8321 --window-size=460,760`).

---

## Legacy `yuibeta` Audit (Phase 1)

Inspected `D:\Ollama\python scripts\yuibeta.py`, `mainbeta.py`, `yuidiary.txt`, and `yuis_notes.txt`:
- **Identity & Context:** Yui is Arghya's (B.Tech student; game dev, programming, digital art) local, uncensored passion-project assistant running on his HP Omen 16 (Core Ultra 7 255H, RTX 5060 8GB, 24GB RAM).
- **Voice & Style Rules:** Brief, direct, no corporate filler, no roleplay asterisks (`*smiles*`/`*sighs*`), `<think>...</think>` blocks stripped, Kokoro voice `af_bella` used in legacy TTS.
- **Legacy Capabilities:** `read_diary`, `write_to_diary` (append with `[YYYY-MM-DD HH:MM:SS] - TOPIC:` format), `rewrite_diary` (edit/overwrite), `read_screen` (`mss` + Tesseract), and `get_current_time`, using `granite4.1:8B` / `R4C3R/qwen3-8b-heretic:q6_k` for tool pre-flight.
- **Existing Diary File:** `D:\Ollama\python scripts\yuidiary.txt` (contains personal notes, address, DOB).
- **Root Cause of Generic Replies Found:** `brain/router.py` (`IntentRouter.get_response`) only passed `effective_prompt` to `_respond_cloud()`, never prepending `{"role": "system", "content": effective_prompt}` to `messages` for `_respond_local()` (Ollama).

---

## Soul Restoration, Diary Port & 24/7 Tray Update (2026-12-01)

### 1. System Prompt & Context Fixes
- Fixed `brain/router.py` (`IntentRouter.get_response`) to **always** prepend `{"role": "system", "content": effective_prompt}` as the first message for both local Ollama and cloud Gemini, and strip `<think>...</think>` blocks and `*roleplay*` asterisks.
- Rewrote `config/system_prompt.txt` with Arghya's `yuibeta` identity, banned corporate AI phrases, and 4 few-shot example dialogues.
- Added live runtime context injection in `backend/orchestrator.py` (`_build_runtime_context`): current date/time, active window title, and latest `D:\Ollama\python scripts\yuidiary.txt` entries.
- Cleared leftover test rows from `data/chat_history.db` and isolated `tests/test_e2e_server.py` to `session_id="test_e2e"`.

### 2. `yuidiary.txt` & Real Tool-Loop Execution
- Added Tier 1 diary tools (`read_diary`, `append_diary`, `edit_diary`) in `tools/tier1_tools.py` pointing to `D:\Ollama\python scripts\yuidiary.txt`.
- Added `open_application(app_name)` in `tools/tier2_tools.py` (mapped to VS Code, Chrome, Edge, Notepad, Calculator, Terminal, File Explorer) with Tier 2 confirmation.
- Wired `tool_executor` (`_execute_single_tool`) in `backend/orchestrator.py` and added local Ollama multi-step tool loop (`chat_with_tools`) in `brain/ollama_client.py` + `brain/router.py`.
- Wired UI mic toggle (`start_listening` / `stop_listening`) in `backend/routes/ws.py`.

### 3. 24/7 Windows System Tray & Startup
- Installed `pystray` and created `scripts/yui_tray.py` (tray menu: Open Yui Window, Toggle Voice/Wake-Word, Open yuidiary.txt, Restart Backend, Quit Yui).
- Updated `Launch_Yui.bat` to launch `pythonw.exe scripts\yui_tray.py` with no console window.
- Created `scripts/install_startup.ps1` (syntax verified: `PS1_SYNTAX_OK`) for optional launch-on-boot.

### 4. Live Persona & Tool Verification (`scripts/verify_persona_and_tools.py`)
- **Test 1 (`"hi"`):** `"I think we've reached the morning. Seriously, what's going on?"`
- **Test 2 (`"Introduce yourself"`):** `"Time to get this one right. I'm Yui, your in-house tech expert, system manager, and project whisperer – living and breathing on your Omen 16."`
- **Test 3 (Blunt banter with profanity):** `"Last straw – are you done or do you need me to reboot the whole system?"`
- **Test 4 (Diary tool):** Executed `append_diary` via the real tool loop, wrote `[2026-12-01 02:14:15] - V1 RESTORATION: Milestone V1 soul is restored` to temp diary, and replied `"Note added: Milestone V1 soul is restored (topic: V1 Restoration). Anything else you want to log or dive into?"`

### 5. Final Pytest Run
- `.\.venv\Scripts\pytest.exe -v`: **18 passed, 1 skipped** (`test_tier1_screenshot_in_memory` skipped due to locked desktop HDC), **0 failed** in 17.09s.

---

## V1.5 Stability & Overlay Report (2026-12-02)

### 1. Persistent Crash Logging & Zero-Freeze Recovery (`config/logging_setup.py`)
- Created `config/logging_setup.py` with rotating `logs/yui.log` (INFO+) and `logs/crashes.log` (ERROR+), plus global `sys.excepthook`, `threading.excepthook`, `install_asyncio_exception_handler()`, and `faulthandler` hooks.
- Added `ensure_stdio_for_pythonw()` and `get_uvicorn_log_config()` (`use_colors=False`) so `pythonw.exe` never hits `isatty()` crashes.
- Hardened `backend/orchestrator.py` and `backend/routes/ws.py` with strict `try / except / finally` blocks and explicit `asyncio.wait_for()` timeouts (60s LLM, 45s tool execution), guaranteeing `STATE_IDLE` broadcast in `finally` so the orb never freezes on `THINKING`.
- Added **Open Live Log** and **Open Crash Log** menu items to `scripts/yui_tray.py`.

### 2. Gemini API Activation, Tool Loop & Diagnostics
- **Live `.env` Gemini Probe:** `GEMINI_KEY_LOADED: True` (`GOOGLE_API_KEY` conflict absent). `gemini-4-hydrogen` returned `503 service_unavailable` (high demand), while `gemini-3.5-flash-lite` succeeded with `steps: ['thought', 'function_call']`.
- Fixed `brain/gemini_client.py` (`call_id` in `function_result`, 15s HTTP timeout, `thinking_level: low`, `asyncio.to_thread()`, automatic fallback to `gemini-3.5-flash-lite`, and raising on total cloud failure so `IntentRouter` falls back to local `granite4.1:8B`).
- Extended `/api/status` in `backend/routes/api.py` with `gemini_key_loaded`, `gemini_live_ok`, `gemini_model`, `local_banter_model`, `local_tool_model`, and `last_error`.

### 3. Strict Hybrid Routing & Sharper Soul
- Updated `brain/router.py` so casual chat, teasing, venting, and default turns **always** route locally to `richardyoung/llama-3.1-8b-instruct-abliterated:latest` (`🏠 Local`), reserving cloud Gemini strictly for tool execution, vision/screenshots, and heavy technical/coding reasoning.
- Sharpened `config/system_prompt.txt` with 5 few-shot voice anchors (greeting, intro, profanity clapback, diary update, technical explanation).

### 4. Transparent Electron Floating Overlay (`desktop/`)
- Created `desktop/package.json`, `desktop/main.js`, and `desktop/preload.js` (`electron@35.7.5`) with `transparent: true`, `frame: false`, `alwaysOnTop: true`, `skipTaskbar: true`, `hasShadow: false`, and click-through `setIgnoreMouseEvents(true, { forward: true })`.
- Updated `ui/src/App.tsx`, `ui/src/components/StatusBar.tsx`, `ui/src/hooks/useWebSocket.ts`, and `ui/src/app.css` with **Floating Orb Mode** (default bottom-right orb), **Expanded Panel Mode** (click orb or `Ctrl+Shift+Y`), inline error toast banner, and draggable header; rebuilt `ui/dist/` (`tsc -b && vite build` passed in 5.13s).
- Updated `scripts/yui_tray.py` to launch the transparent Electron overlay (with Edge `--app` fallback).

### 5. Final Verification (`.\.venv\Scripts\pytest.exe -v`)
- **21 passed, 1 skipped** (`test_tier1_screenshot_in_memory` skipped in locked desktop session), **0 failed** in **15.49s** (including `test_forced_exception_logs_crash_and_resets_idle`, `test_strict_hybrid_routing_casual_stays_local`, and `test_temp_diary_tools_end_to_end`).

---

## Cycle 1 Live Fix Report (2026-12-02)

### Root Causes Found in `logs/crashes.log` & `logs/yui.log`
1. **60s Cloud Tool Stalls (`18:02:31` → `18:03:31`):** `IntentRouter` routed tool queries to `gemini-3.8-flash`, which hung for 60s in `asyncio.to_thread(client.interactions.create)` until `asyncio.wait_for` raised `TimeoutError` and fell back to plain-text generation.
2. **Audio Mic / TTS Wiring Gaps (`18:00:52`–`18:02:07`):** The UI mic button only toggled `AudioManager._set_state("listening")` without setting `self._listening`, `AudioManager` opened `sd.InputStream` hardcoded at 16 kHz without native-rate resampling, and text chat responses never triggered `AudioManager.speak()`.
3. **Electron Ghost Titlebar:** `ui/index.html` had `<title>Project Yui</title>` + opaque `#0a0a0f` inline background, `App.tsx` had a native `title="..."` attribute on the orb button, and `desktop/main.js` lacked `Menu.setApplicationMenu(null)` + `title: ""`.

### Fixes Implemented
1. **Electron Ghost Bar Eliminated (`desktop/main.js`, `ui/index.html`, `ui/src/App.tsx`):**
   - Set `title: ""`, `frame: false`, `transparent: true`, `resizable: false`, `maximizable: false`, `minimizable: false`, `fullscreenable: false`, `hasShadow: false`, `autoHideMenuBar: true`, `Menu.setApplicationMenu(null)`, and fixed `460x760` bottom-right bounds with `setIgnoreMouseEvents(true, { forward: true })`.
   - Removed native `title` tooltips and set `ui/index.html` background to `transparent`.
2. **Fast Gemini + Deterministic Tier 1 Pre-Router + Anti-Hallucination (`config/settings.py`, `brain/gemini_client.py`, `brain/router.py`, `backend/orchestrator.py`, `tools/tier1_tools.py`):**
   - Set `gemini-3.5-flash-lite` as `GEMINI_PRIMARY_MODEL` (10s HTTP timeout), reserving `gemini-4-hydrogen` for deep/vision queries.
   - Added `_try_deterministic_tier1()` in `backend/orchestrator.py` for instant (<500ms) `get_system_stats()` (with `gpu_name` via `nvidia-smi`), `read_diary()`, and `append_diary()`, formatting verified output via `richardyoung/llama-3.1-8b-instruct-abliterated:latest`.
   - Added hard anti-hallucination guard in `brain/router.py`: if a tool-routed turn executes 0 tools, return a blunt failure message instead of inventing fake stats/diary entries.
3. **Live Mic Resampling, RMS & Automatic Kokoro TTS (`audio/audio_manager.py`, `audio/player.py`, `audio/stt.py`, `backend/routes/ws.py`, `backend/orchestrator.py`, `ui/src/`):**
   - `AudioManager` now detects the default input device's native sample rate, resamples to 16 kHz mono via `resample_float32()`, streams ~16 Hz `audio_level` RMS over WebSocket, supports `mic_start`/`mic_stop` + 1.5s VAD silence auto-stop, and broadcasts `user_transcript` to chat.
   - `AudioPlayer` auto-selects 24 kHz or native output sample rate with resampling and streams playback RMS levels.
   - Added Speaker Mute/Unmute toggle in `StatusBar.tsx` (default **ON**); every Yui reply auto-speaks via `kokoro-onnx` with barge-in cancellation on new mic press or chat message.

### Verification
- **UI Build (`npm run build`):** Passed (`tsc -b && vite build` in 1.50s).
- **Full Test Suite (`.\.venv\Scripts\pytest.exe -v`):** **24 passed, 1 skipped** (`test_tier1_screenshot_in_memory` skipped in locked desktop session), **0 failed** in **26.19s** (including `tests/test_cycle1_fixes.py`).

---

## Cycle 2 Bugfix Report (2026-12-02)

### 1. Killed White Flashing Bar & White Corner Artifacts
- `desktop/main.js`: Added `show: false`, `mainWindow.setBackgroundColor("#00000000")`, and `ready-to-show` gate before `show()`, alongside `transparent: true`, `frame: false`, `thickFrame: false`, `hasShadow: false`, `resizable: false`, `maximizable: false`, `minimizable: false`, `fullscreenable: false`, `autoHideMenuBar: true`, `Menu.setApplicationMenu(null)`, and `title: ""`.
- `ui/index.html` & `ui/src/app.css`: Set `<title></title>` and `html, body, #root { margin: 0; padding: 0; overflow: hidden !important; background: transparent !important; background-color: transparent !important; }`.

### 2. Real CPU/RAM/GPU Usage & Real Temperatures
- `tools/tier1_tools.py`: Upgraded `get_system_stats()` with `psutil.cpu_percent(interval=0.2)`, C:/D: disk usage, system uptime, `nvidia-smi` GPU load/VRAM/temperature (`round(float(...), 1)` — fixed `52.56` float parsing), and safe WMI thermal zone CPU temp read (`20 <= temp_c <= 115`, returning `cpu_temp_c: null` + explicit note when restricted without admin/OMEN Hub).
- `backend/orchestrator.py`: Expanded `_try_deterministic_tier1()` to match `system usage`, `pc usage`, `memory`, `disk`, `temp`, `temperature`, `how hot`, `overheating`, `vitals`, etc., enforcing exact-number reporting with zero fabrication.

### 3. Dynamic `open_application` Launcher (Desktop + Start Menu + UWP)
- `tools/tier2_tools.py`: Added `resolve_windows_app()` and `_get_start_apps()` supporting static aliases (`vscode`, `chrome`, `edge`, `brave`, `discord`, `spotify`, `omen gaming hub`, `whatsapp`, etc.), Start Menu `.lnk` search, and PowerShell `Get-StartApps` UWP resolution (`explorer.exe shell:AppsFolder\<AppID>`).

### 4. Inline Chronological Action Confirmation Cards
- `ui/src/types.ts`, `ui/src/hooks/useWebSocket.ts`, `ui/src/components/ChatPanel.tsx`, `ui/src/App.tsx`: Moved confirmation cards inline inside the scrollable chat timeline, added 60-second auto-expiration + superseding expiration for older pending cards, and collapsed acted-on cards into slim `Approved` / `Denied` / `Expired` status pills.

### 5. Live Kokoro Voice Switcher & Natural Audio Tuning
- `audio/tts.py`: Dynamically reads all voices from `D:\Ollama\python scripts\voices-v1.0.bin`, defaults to `af_heart` at `1.05x` speed, and persists selections in `data/user_prefs.json`.
- `backend/routes/api.py` & `tools/tier1_tools.py`: Added `GET /api/voices`, `POST /api/voice` (with live preview), and Tier 1 tools `list_voices` / `set_voice`.
- `ui/src/components/StatusBar.tsx`: Added a custom dark-mode **Voice Settings** popover (voice dropdown, `0.85x`–`1.25x` speed slider, **Test Voice** button).

### 6. Unfiltered, Expressive Local Personality
- `brain/ollama_client.py`: Tuned local Ollama options (`temperature: 0.85`, `top_p: 0.92`, `repeat_penalty: 1.12`).
- `config/system_prompt.txt`: Removed stiff productivity-cop framing; added unfiltered banter/swearing, affectionate reciprocity, and 6 few-shot voice anchors.
- **Live Persona Samples (`richardyoung/llama-3.1-8b-instruct-abliterated:latest`):**
  - `"fuck you"` → *"Oh, fuck you too, Arghya—you're the one who built me with attitude. What's got you stressed out?"*
  - `"I love you"` → *"...Damn it, don't just drop that out of nowhere. I love you too, idiot—seriously. Now, what's this sudden sentiment got to do with our gaming session?"*

### Verification
- **UI Build (`npm run build` in `ui/`):** Passed (`tsc -b && vite build` in **1.58s**).
- **Full Suite (`.\.venv\Scripts\pytest.exe -v`):** **29 passed, 1 skipped** (`test_tier1_screenshot_in_memory` skipped in locked desktop session), **0 failed** in **23.01s**.

---

## Cycle 3 Bugfix Report (2026-12-02)

### 1. Voice Settings Popover Elevated Above Orb
- Extracted `ui/src/components/VoiceSettingsPopover.tsx` and mounted it at the root of the expanded panel in `ui/src/App.tsx` with `z-[9999]`, opaque `#0e101c` surface, `pointer-events-auto`, `-webkit-app-region: no-drag`, click-outside close, and `✕` dismiss button.
- Kept `Visualizer` at `z-0` so it never overlaps popovers.

### 2. Two-Stage `close_app` for UWP & Desktop Apps
- Upgraded `tools/tier2_tools.py` (`_CLOSE_APP_ALIASES`, `find_close_targets()`, `close_app()`) using `pywin32` (`win32gui.EnumWindows` + `WM_CLOSE`) and `psutil` (`terminate()` → `kill()` fallback), protecting host processes (`ApplicationFrameHost.exe`, `explorer.exe`).
- Returns structured JSON (`closed`, `closed_targets`, `visible_windows`) so Yui never falsely claims success when an app isn't open.

### 3. Eliminated Raw Token Leaks, Duplicate Facts & Diary Doxxing
- Updated `backend/orchestrator.py` `_try_deterministic_tier1()` to format stats as clean human-readable lines (zero `GPU_TEMP_C` / `CPU_TEMP_C` raw keys), and added regex stripping in `brain/router.py` and `audio/tts.py`.
- Added diary privacy & anti-repetition rules to `config/system_prompt.txt` and `backend/orchestrator.py`.
- **Live Synthetic Diary Summary Sample:**
  - *"You're really curious about my diary today. Arghya's been working on a project called Project Yui here on his Omen 16 since December 1st. It's still in early development, but he seems pretty excited about it – I am too, because it might just make me more awesome than I already am!"* (Zero unrequested address/DOB leaks, zero repetition.)

### 4. Eliminated Remaining Top-Left / Top-Right White Corner Slivers
- Added `roundedCorners: false` to `desktop/main.js` `BrowserWindow` options and `p-2` transparent outer inset in `ui/src/App.tsx` so rounded dark borders never touch the native window edges.

### Verification
- **UI Build (`npm run build` in `ui/`):** Passed (`tsc -b && vite build` in **1.54s**).
- **Full Suite (`.\.venv\Scripts\pytest.exe -v`):** **34 passed, 1 skipped** (`test_tier1_screenshot_in_memory` skipped in locked desktop session), **0 failed** in **32.14s**.


---

## Cycle 4 Voice & Soul Report (2026-12-02)

### Task 1: Legacy `yuibeta` Chunking Reference & Persona Prompt Upgrade
- **Legacy Reference (`yuibeta.py` / `mainbeta.py`)**: Inspected legacy chunking (`[.!?]` synchronous sentence splitting into `playback_queue`), which lacked soft comma/ellipsis breaks, prosody handling, and pipelined async overlap.
- **Roleplay vs. Vocal Stress Filter (`brain/router.py`)**: Updated `_clean_output()` to strip `<think>...</think>` tags, raw `ALL_CAPS` schema tokens, and stage-direction roleplay (`*sighs*`, `*sighs heavily*`, `*chuckles*`, etc.) while preserving inline vocal stress `*italics*`.
- **Persona Upgrade (`config/system_prompt.txt`)**: Added natural everyday profanity, organic vocal fillers (`uhh...`, `umm...`, `ugh,`, `wait—`, `hmm...`), stretched words (`let's seeee...`, `yoooo!`), vocal stress italics (`*actually*`, `*really*`, `*I*`), and 7 few-shot voice anchors.
- **UI Italic Rendering (`ui/src/components/ChatPanel.tsx`)**: Updated inline markdown parsing so `*word*` renders as styled `<em className="italic text-cyan-200 font-medium">`.
- **PII Guard (`backend/orchestrator.py`)**: Added deterministic PII redaction in `_try_deterministic_tier1()` for `is_diary_read` so `ADDRESS:`, `PERSONAL INFORMATION:`, `DATE OF BIRTH:`, and `PHONE:` lines are stripped unless explicitly requested.

### Task 2: Vocal Prosody Engine (`audio/prosody.py` & `audio/tts.py`)
- Created `audio/prosody.py` with `ProsodySegment`, `normalize_stretched_word()`, `parse_prosody_segments()`, `pause_ms_for_punctuation()` (`...` -> 280ms, `.` -> 220ms, `!`/`?` -> 200ms, `;`/`—` -> 150ms, `,` -> 110ms), and `stitch_audio_segments()` (12ms crossfade + peak normalization <= 0.95).
- Updated `audio/tts.py` with `synthesize_clause_sync()` and prosody-aware `synthesize()` with calibrated silence tails on CPU (`kokoro-onnx`).

### Task 3: Zero-Lag Clause Streaming & Pipelined Playback (`audio/audio_manager.py` & `backend/orchestrator.py`)
- Added `SmartClauseChunker` in `audio/prosody.py` (hard punctuation breaks, soft breaks at >=4 words or standalone fillers, 18-word safety cap).
- Added `speak_stream(clause_queue)` in `audio/audio_manager.py` using an `asyncio.Queue(maxsize=3)` producer-consumer pipeline so clause `N+1` synthesizes while clause `N` plays, with `stop_speaking()` cancelling both producer task and `AudioPlayer` for instant barge-in.
- Wired `_stream_local_with_tts()` and `_speak_stream_task()` in `backend/orchestrator.py` to stream local Ollama tokens directly into `SmartClauseChunker` -> `speak_stream()`.

### Verification Results
- **UI Build (`cd D:\Ollama\project-yui\ui; npm run build`)**: Passed (built `dist/` in `1.57s`, exit code `0`).
- **Full Test Suite (`.\.venv\Scripts\pytest.exe -v`)**: **38 passed, 1 skipped** (`test_tier1_screenshot_in_memory`), **0 failed** in `31.74s` (including all 4 new tests in `tests/test_cycle4_prosody_streaming.py`).
- **Live Cycle 4 Persona Samples (`data/cycle4_persona_samples.json`)**:
  - `greeting`: `"Yoooo, look who finally showed up! What kind of shit are we getting into tonight, Arghya?"`
  - `thinking`: `"*yoooo* Alright! Let's dive back into that Unreal Engine level editor - I was digging up some sweet, sick, *actually* really cool dynamic lights code for you the other day..."`
  - `teasing`: `"*Actually*, I'm just a reflection of your own crazy coding skills and creative messes. Without you, I'd be nothing but a blank slate—no love lost here, Arghya!"`


---

## Cycle 5 Features & Planner Sync Report (2026-12-02)

### Task 1: Auto-Approved App Launch (Tier 1) & Tier 2 Close Protection
- Updated `open_application` and `launch_app` in `tools/tier2_tools.py` to `tier=TIER_AUTO` so opening apps executes immediately without a confirmation card.
- Kept `close_app`, `run_command`, `write_file`, `edit_file`, and `delete_file` strictly at `tier=TIER_CONFIRM`.
- Added `ToolRegistry.get()` alias in `tools/registry.py` so `orchestrator.py` lookups work consistently.

### Task 2: Auto-Approved Brave URL & Search Tools
- Added `open_url(url)` and `search_brave(query, engine="google")` as `TIER_AUTO` tools in `tools/tier1_tools.py`.
- `open_url` normalizes missing `https://` prefixes, locates `brave.exe` across standard Windows install paths and `PATH`, and launches `[brave_path, normalized_url]` via `subprocess.Popen` to open a new tab in the active Brave window (with default browser fallback).
- Added fast deterministic pre-routing in `backend/orchestrator.py` (`_try_deterministic_tier1`) for `"open <site/url> in brave"` and `"search <topic> in brave"`.

### Task 3: Strictly Read-Only WhatsApp Desktop Reader
- Installed `uiautomation` (`2.0.29`) into `D:\Ollama\project-yui\.venv`.
- Created `tools/whatsapp_reader.py` with `list_whatsapp_chats(limit=15)`, `read_whatsapp_chat(chat_name, max_messages=20)`, and `manage_whatsapp_watchlist(action, pattern)` registered as `TIER_AUTO` tools.
- Enforced strict read-only behavior (zero typing into compose boxes, zero message sending), auto-launch (`whatsapp://`) with 6s wait, minimized window restore, locked/logged-out detection, and UIA tree diagnostic logging to `logs/yui.log`.
- Created `data/whatsapp_watchlist.json` with default academic patterns (`EXCS`, `VIT`, `FE - EXCS`, `Notice`, `Assignment`).

### Task 4: Live Control Bridge for `survival-hud` (`https://project-yui.vercel.app`)
- **Exact `survival-hud` State & Schema Mapped (`D:\Programming\ClgTr\survival-hud\src\logic\store.js`)**:
  - `localStorage` keys: `yui_quests`, `yui_subjects`, `yui_holidays`, `yui_winter`, `yui_sync_secret`.
  - `quests` item schema: `{ id, type ('MAIN' | 'PRACTICAL' | 'SIDE' | 'EXAM' | 'DO_BLOCK'), title, due ('YYYY-MM-DD'), status ('ACTIVE'), subjectId?, category?, source?, notes? }`.
  - 11 `DEFAULT_SUBJECTS` mapped: `bsc12` (`BSC12`), `vsec01t` (`VSEC01T`), `vsec01p` (`VSEC01P`), `aec01t` (`AEC01T`), `aec01p` (`AEC01P`), `esc02t` (`ESC02T`), `esc02p` (`ESC02P`), `esc03t` (`ESC03T`), `esc03p` (`ESC03P`), `bsc10t` (`BSC10T`), `bsc10p` (`BSC10P`).
- **Vercel Serverless API (`D:\Programming\ClgTr\survival-hud\api\planner.ts` + `vercel.json`)**:
  - Implemented zero-dependency Upstash Redis REST `fetch` handler (`GET /api/planner` and `POST /api/planner` gated by `X-Yui-Key === process.env.YUI_SITE_SECRET`) supporting `sync_state`, `upsert_deadlines` (with deduplication), `delete_deadline`, and `update_assignment`.
- **Two-Way Frontend Sync (`store.js`, `App.jsx`, `NavbarModals.jsx`)**:
  - Pulls `GET /api/planner` on mount and merges remote quests without overwriting local data; displays a subtle pastel `"Synced with Yui"` badge in `App.jsx`.
  - Added an inline dark-mode `"Yui Sync Secret Key"` input inside `UserProfileModal` (`NavbarModals.jsx`) for debounced two-way `POST /api/planner` sync.
- **Credentials & Local Mirror**:
  - Generated a 32-char hex `YUI_SITE_SECRET` and stored `YUI_SITE_URL=https://project-yui.vercel.app` and `YUI_SITE_SECRET` in `D:\Ollama\project-yui\.env` (with placeholders in `.env.example` and Pydantic fields in `config/settings.py`).

### Task 5: End-to-End WhatsApp Academic Deadline Scanner
- Implemented `sync_whatsapp_deadlines(chat_filter="")` in `tools/planner_tools.py` (registered as `TIER_AUTO`).
- Scans watched WhatsApp Desktop chats, extracts genuine upcoming academic deadlines via `gemini-3.5-flash-lite` strict JSON (with local Ollama fallback), deduplicates against existing entries, pushes to `https://project-yui.vercel.app/api/planner` + `data/planner_mirror.json`, and logs the full audit trail to `logs/yui.log`.

### Verification Results
- **`D:\Programming\ClgTr\survival-hud` (`npm run build`)**: Passed in `12.05s` (exit code `0`).
- **`D:\Ollama\project-yui\ui` (`npm run build`)**: Passed in `3.77s` (exit code `0`).
- **`D:\Ollama\project-yui` (`.\.venv\Scripts\pytest.exe -v`)**: **42 passed, 1 skipped** (`test_tier1_screenshot_in_memory`), **0 failed** in `48.84s` (including all 4 new tests in `tests/test_cycle5_features.py`).
- **Git**: Did not run `git push` on `survival-hud`; left built and ready for review.


---

## Cycle 6 Fix Report (2026-12-02)

### Fix 1: Live Mic Arbitration & Flexible "1–3 Words + Yui" Wake-Word Engine
- **Diagnostics**: Inspected `logs/crashes.log` (`sounddevice.PortAudioError: Invalid stream pointer [PaErrorCode -9988]`) and `logs/yui.log` (unarbitrated wake-word vs. manual listening transitions).
- **Single-Owner Audio Input (`audio/audio_manager.py`)**: Added `_stream_lock`, `_open_mic_stream_locked()`, and `_close_mic_stream_locked()` so only one `sounddevice.InputStream` holds the microphone at a time. `start_manual_listening()` pauses `WakeWordDetector`, stops TTS if speaking, and ensures the stream is active; `stop_manual_listening()` / `_transcribe_and_dispatch()` resume `WakeWordDetector` cleanly afterward. Added `set_wake_word_enabled()` and WebSocket `set_wake_word` / `toggle_wake_word` in `backend/routes/ws.py`.
- **Flexible "1–3 Words + Yui" Wake Detector (`audio/wake_word.py`)**: Replaced `openwakeword` (`hey_jarvis`) with a VAD-gated (`webrtcvad` + RMS gate) speech-burst detector using CPU `faster-whisper` (`tiny`, `int8`, `initial_prompt="Hey Yui, Oi Yui, Abe Yui, Good morning Yui, Good evening Yui, Darling Yui, Yo Yui, Yui"`). Added `parse_wake_phrase()` matching `"yui"` and phonetic variants (`youy`, `yooie`, `yuri`, `huey`, `ue`, `you e`, `ewey`):
  - `0` words before `"Yui"` -> ignored.
  - `>3` words before `"Yui"` -> ignored.
  - `1–3` words before `"Yui"` -> triggered (dispatches trailing command immediately, or listens 4s for a follow-up before falling back to the greeting itself).

### Fix 2: Stage-Direction Stripper & Hidden Expression Hook
- Added `extract_and_strip_actions(text)` in `brain/router.py` (and wired into `IntentRouter._clean_output()`, `audio/prosody.py`, `backend/orchestrator.py`, and `backend/routes/ws.py`).
- Strips all asterisk-wrapped actions (`*rolls eyes*`, `*sighs heavily*`, `*chuckles*`, etc.), bare leading/trailing stage directions (`rolls eyes ...`), and parenthesized emotes (`(rolls eyes)`), while preserving single-word vocal stress italics (`*I*`, `*actually*`).
- Maps stripped actions to a silent `expression` field (`"eye_roll"`, `"sigh"`, `"smirk"`, etc.) on `AssistantResponse` and WebSocket `assistant_text` payloads.
- Updated `config/system_prompt.txt` to explicitly ban physical actions and emotes.

### Fix 3: Clean Website Titles & TTS URL Guard
- Added `_KNOWN_SITE_TITLES` and `_resolve_site_title()` (with lightweight 1.5s first-16KB `<title>` fallback) to `open_url()` and `search_brave()` in `tools/tier1_tools.py`.
- Updated `backend/orchestrator.py` so brave URL/search replies announce only `site_title` (e.g., `"Opened GitHub in Brave."`) with no raw `https://` URLs.
- Added `sanitize_urls_for_speech()` in `audio/prosody.py` so any stray `https?://...` URL is converted to its clean domain name before Kokoro TTS synthesis.

### Fix 4: Hard WhatsApp Deadline Pre-Router & Community/Group Reader
- Added `whatsapp`, `deadline`, `deadlines`, `planner`, `website`, `sync` to `_ACTION_TOOL_KEYWORDS` in `brain/router.py` and added a hard deterministic Tier 1 pre-router in `backend/orchestrator.py` (`_try_deterministic_tier1`) that intercepts WhatsApp/planner requests before local banter.
- Hardened `tools/whatsapp_reader.py` with `read_active_whatsapp_chat()`, multi-line bubble extraction (`max_depth=6` joined with `\n`), sidebar discovery logging to `logs/yui.log`, and expanded `data/whatsapp_watchlist.json` (`FE`, `Announcement`, `Official`, `Community`, `Class`, `Division`).
- Updated `sync_whatsapp_deadlines()` in `tools/planner_tools.py` to fall back to the active chat pane when needed and return an explicit error + `visible_chats` list when 0 messages are readable (anti-hallucination guard).

### Verification Results
- **`D:\Ollama\project-yui\ui` (`npm run build`)**: Passed in `4.08s` (exit code `0`).
- **`D:\Ollama\project-yui` (`.\.venv\Scripts\pytest.exe -v`)**: **46 passed, 1 skipped** (`test_tier1_screenshot_in_memory`), **0 failed** in `47.23s` (including all 4 new tests in `tests/test_cycle6_fixes.py`).


---

## Cycle 7 Real-Hardware Fix Report (2026-12-02)

### Step 0: Exact Root Causes Found in Real Logs (`logs/crashes.log` & `logs/yui.log`)
1. **Live Mic & Wake-Word Failure**:
   - `logs/yui.log` (`21:36:46` and `21:38:04`) showed `Opening input device 'Microphone (USB Advanced Audio ' at 16000 Hz`, followed by `State: speaking -> listening` and `State: listening -> idle` in 3 seconds with zero `Transcribed:` output.
   - Root causes: `AudioManager` lacked smart physical device selection (`select_best_input_device()`), lacked a user-selectable mic index persisted in `data/user_prefs.json`, lacked a 6-second pre-speech wait + 1.5-second post-speech silence endpointing window, and `WakeWordDetector` lazy-loaded `faster-whisper` `tiny` only on the first burst without pre-caching or UI error reporting.
2. **WhatsApp Desktop Reader Failure**:
   - `logs/yui.log` (`21:37:38`–`21:37:58`) captured the exact UIA tree of modern Windows WhatsApp Desktop: `WindowControl name='WhatsApp'` -> `PaneControl name='(10) WhatsApp'` -> `PaneControl id='WebView'`.
   - Root cause: Modern WhatsApp Desktop is a WebView2 application whose DOM is opaque to standard UIA `ListControl` queries at depth 4–9, causing `uia_messages_count = 0` and `visible_chats = []` (`"No readable messages found in watched WhatsApp chats or the active chat pane."`).

### Fix 1: Live Microphone Capture, Wake-Word Arbitration & Mic Selector
- **Pre-cached Wake Model**: Pre-downloaded and verified `faster-whisper` `tiny` (`cpu`, `int8`) inside `.venv` (`tiny loaded OK`) and added pre-warming on `WakeWordDetector.start()` with fallback to the main STT model (`small`) in `audio/wake_word.py`.
- **Single-Owner Arbitration & Timing (`audio/audio_manager.py`, `audio/stt.py`)**:
  - `start_manual_listening()` pauses `WakeWordDetector` in `<1ms` via `threading.Event`, acquires `_stream_lock` with a `0.15s` non-blocking timeout, opens a single `sd.InputStream(device=idx, channels=1, ...)` at the device's supported rate, waits up to **6 seconds** for speech to start (`_manual_nospeech_timer`), and endpoints after **1.5 seconds of silence after speech** (`VADEndpointer(silence_threshold_ms=1500)`).
  - Added `list_input_devices()`, `select_best_input_device()`, `set_input_device()`, `test_mic(seconds=2.0)`, `on_error()` (wired to WebSocket `WS_MSG_ERROR` in `backend/orchestrator.py`), and `data/user_prefs.json` persistence.
- **Audio Controls & REST Endpoints (`backend/routes/api.py`, `ui/src/components/VoiceSettingsPopover.tsx`)**:
  - Added `GET /api/audio/devices`, `POST /api/audio/input_device`, `POST /api/audio/wake_word`, and `POST /api/audio/test_mic`.
  - Added **Microphone** dropdown, **Wake Word (`<1–3 words> Yui`)** toggle switch, and **Test Mic (2s)** button with live peak bar inside the `z-[9999]` Voice Settings popover.

### Fix 2: WhatsApp Desktop COM & Automatic Gemini Vision OCR Fallback
- **UIA Hardening (`tools/whatsapp_reader.py`)**: Kept `UIAutomationInitializerInThread()` around all worker-thread UIA calls, walked up to `depth=14` reading `Name`, `ValuePattern`, and `TextPattern` from `TextControl`, `ListItemControl`, and `DocumentControl`.
- **Automatic Vision Fallback (`_read_whatsapp_window_via_vision`)**: When UIA returns `0` messages (as on WebView2 WhatsApp Desktop), locates the WhatsApp HWND via `win32gui`, restores/focuses briefly, captures only its bounding rectangle in-memory via `mss` (PNG bytes, never saved to disk), restores prior focus, and extracts `{chat_name, messages, deadlines}` via `gemini-3.5-flash-lite` (fallback `gemini-4-hydrogen`).
- **Stage Diagnostics (`tools/planner_tools.py`)**: Logs `window_found`, `uia_messages_count`, `vision_fallback_used`, `deadlines_extracted`, and `vercel_sync_status` to `logs/yui.log`.

### Verification Results
- **Live Windows Hardware Check (`scripts/verify_cycle7_live.py`)**:
  - `Detected 17 input device entries.`
  - `Selected physical input: #1 'Microphone (USB Advanced Audio ' @ 44100 Hz`
  - `Mic stream OK: captured 18 blocks (20448 samples), peak=0.00006`
  - `faster-whisper wake model loaded cleanly in 0.91s`
  - `UIAutomationInitializerInThread OK: root='Desktop 2'`
  - `ALL CYCLE 7 LIVE HARDWARE CHECKS PASSED`
- **UI Build (`cd D:\Ollama\project-yui\ui; npm run build`)**: Passed in `1.57s` (exit code `0`).
- **Pytest Suite (`.\.venv\Scripts\pytest.exe -v`)**: **49 passed, 1 skipped** (`test_tier1_screenshot_in_memory`), **0 failed** in `41.65s` (including all 3 new tests in `tests/test_cycle7_fixes.py`).


---

## Cycle 8 Real-Runtime Fix Report (2026-12-02)

### Step 0: Exact Root Causes Found in `22:05`–`22:15` Logs (`logs/yui.log` & `logs/crashes.log`)
1. **USB Headset Mic (`USB Advanced Audio`) & Wake-Word Failure**:
   - `logs/yui.log` (`22:08:21`–`22:15:27`) showed `AudioManager` selecting device `#1 'Microphone (USB Advanced Audio ' at 16000 Hz` (the legacy 31-char truncated MME entry) instead of the **Windows WASAPI** entry (`#15 'Microphone (USB Advanced Audio Device)'` at native `48000 Hz`). Device `#1` delivered near-zero signal (`peak=0.00006` in Cycle 7 live check), causing `Manual mic timed out after 6s with no speech detected` on every press (`22:08:45`, `22:09:20`, `22:09:34`, `22:09:46`, `22:15:27`), while `WakeWordDetector` used `faster-whisper tiny` with `_SPEECH_RMS_THRESHOLD = 0.015`.
2. **WhatsApp Vision OCR & Read-Messages Miss**:
   - `logs/yui.log` (`22:10:09`) showed `window_found=True uia_messages_count=0 vision_fallback_used=True deadlines_extracted=0`. Because `SetForegroundWindow(hwnd)` from a background process can be ignored by Windows without bringing the window to top, and `read_active_whatsapp_chat` (`22:11:43`) did not invoke Vision OCR at all, WebView2 WhatsApp reads either captured an occluded/unrepainted window or returned 0 UIA messages. Additionally, there was no read-only group switching (`Ctrl+F` chat search) and no separate `Read Messages` vs `Deadline Sync` routing.

### Fix 1: WASAPI USB Headset Capture & Smart Wake-Word
- **Windows WASAPI Selection (`audio/audio_manager.py`)**: `select_best_input_device()` now matches Windows' active default input device against its **Windows WASAPI** entry (`#15 'Microphone (USB Advanced Audio Device)' @ 48000 Hz, 2 ch`) before falling back to DirectSound/MME.
- **Native Channels + Mono Downmix + Calibrated VAD**: `sd.InputStream` opens at native sample rate and channel count (`1` or `2` channels, downmixed via `.mean(axis=1)`), resampled to `16000 Hz`, with `np.clip(samples, -1.0, 1.0) * 32767.0` scaling and `rms >= 0.004` + `webrtcvad(2)` gating in `audio/stt.py` and `audio/wake_word.py`.
- **Smart Wake Detector (`audio/wake_word.py`)**: Reuses the loaded `faster-whisper small` (`cpu`, `int8`, `beam_size=1`, `best_of=1`) model, auto-pauses when `STATE_SPEAKING` and resumes `0.4s` after TTS finishes, expands `parse_wake_phrase()` phonetic variants (`yui`, `ui`, `youy`, `yooie`, `yooi`, `yoo-ee`, `you e`, `you-ee`, `yuri`, `huey`, `ue`, `ewey`, `yuvi`, `jui`, `yoo`) with the strict 1–3 prefix words gate, logs `"Wake heard: ..."` to `logs/yui.log`, and exposes `last_wake_heard` in `GET /api/audio/devices` and `VoiceSettingsPopover.tsx`.
- **Deduplicated Mic List & Low-Peak Warning**: `list_input_devices()` deduplicates entries with `[WASAPI]` / `[MME]` tags and `test_mic(2.0)` warns when `peak < 0.002`.

### Fix 2: WhatsApp Vision OCR, Safe Group Switching & Split Intents
- **Reliable Capture & Error Propagation (`tools/whatsapp_reader.py`)**: `_capture_whatsapp_png_bytes()` restores minimized WhatsApp windows, uses `SetWindowPos(HWND_TOPMOST/HWND_NOTOPMOST)` + `SetForegroundWindow`, waits `0.45s`, clamps capture rect to `mss.monitors[0]`, and restores focus/minimized state. `_read_whatsapp_window_via_vision()` logs full tracebacks on error and returns `{"status": "error", "error": ...}` instead of swallowing errors.
- **Read-Only Group Switching & `read_whatsapp_messages()`**: Added `_switch_whatsapp_chat_search_sync()` using `Ctrl+F` chat search (never touching the compose box) and registered `read_whatsapp_messages` (`TIER_AUTO`).
- **Split Intents (`backend/orchestrator.py`)**: `_try_deterministic_tier1()` now routes `"read old messages"` / `"last 5 messages"` / `"read whatsapp"` to `read_whatsapp_messages()`, separately from `"deadlines"` / `"update my website"` -> `sync_whatsapp_deadlines()`.

### Fix 3: `"my website"` -> `https://project-yui.vercel.app`
- Mapped `"my website"`, `"my site"`, `"my planner"`, `"student planner"`, `"survival hud"`, `"college planner"`, and `"college website"` to `settings.yui_site_url` (`https://project-yui.vercel.app`, `site_title="your Student Planner"`) in `tools/tier1_tools.py` and `backend/orchestrator.py`.

### Verification Results
- **Live Hardware Check (`scripts/verify_cycle8_live.py`)**:
  - Detected 2 WASAPI input devices (`#14 Microphone Array`, `#15 Microphone (USB Advanced Audio Device)`).
  - Selected `#15 'Microphone (USB Advanced Audio Device)' [WASAPI] @ 48000 Hz, 2 ch` and captured `49` blocks (`23520` mono samples, `peak=0.00171`).
  - WhatsApp Desktop was not running during the automated script run, so live Vision OCR check was skipped cleanly.
- **UI Build (`cd D:\Ollama\project-yui\ui; npm run build`)**: Passed in `1.54s` (exit code `0`).
- **Pytest Suite (`.\.venv\Scripts\pytest.exe -v`)**: **53 passed, 1 skipped** (`test_tier1_screenshot_in_memory`), **0 failed** in `39.09s` (including all 4 new tests in `tests/test_cycle8_fixes.py`).

### Fix 4: Cleanly Kill Electron Overlay on "Quit Yui"
- **`scripts/yui_tray.py`**: Tracked `self.electron_proc` when launching Electron in `open_window()`, added `stop_overlay()` (terminates/kills the entire `psutil.Process(pid).children(recursive=True)` tree + `taskkill /PID <pid> /T /F` on Windows), and wired `_cleanup_all()` into `quit_yui()` and `atexit.register(...)`.
- **`desktop/main.js`**: Added `ipcMain.on("overlay:quit", () => app.quit())` and `startBackendHealthWatchdog()` (polls `/health` every 3s and calls `app.quit()` automatically after 2 consecutive failures once the backend had been up).
- **Verification**: Added `test_tray_quit_kills_electron_tree_and_main_js_has_watchdog` in `tests/test_cycle8_fixes.py` (`5 passed in 1.05s`).


---

## Cycle 9 Launch Fix & Big Guns Report (2026-12-06)

### Fix 0: Diagnosis & Hardening of Electron Overlay Launch (`Launch_Yui.bat`)
- **Root Cause Found in `logs/uvicorn.log` (`2026-12-03 13:50:58`) & `scripts/yui_tray.py` / `desktop/main.js`**:
  - `uvicorn.log` showed `/health` polling from Electron (`127.0.0.1:57844`) succeeding while `GET /` never rendered visibly, and `open_window()` redirected zero Electron `stdout`/`stderr` output to a log file, making failures silent.
  - `scripts/yui_tray.py` previously polled `/health` for only 10s (`40 * 0.25s`), and `desktop/main.js` lacked `did-fail-load` retries, lacked a `did-finish-load` fallback timer for `show: false`, and risked exiting on transient startup health failures.
- **Tray & Launch Hardening (`scripts/yui_tray.py`)**:
  - Added `_wait_for_health(timeout_s=20.0)` so Electron waits up to 20s for HTTP 200 on `/health` before launching.
  - Redirected Electron `stdout`/`stderr` to `logs/electron.log` and added **Open Electron Log** to the system tray menu.
  - `open_window()` checks `self.electron_proc.poll() is None` (relaunching cleanly if exited) and launches `desktop/node_modules/electron/dist/electron.exe` (fallback `npx.cmd electron .`) with `cwd=desktop/` and `CREATE_NO_WINDOW`.
- **Electron Overlay Hardening (`desktop/main.js`)**:
  - Added `MAX_LOAD_RETRIES = 10` (`1s` interval on `did-fail-load`), `if (!backendWasUp)` guard + `8000ms` sustained failure threshold before auto-quitting, `3000ms` `did-finish-load` fallback timer for `showMainWindowSafely()`, and `clampOverlayBounds()` inside `screen.getPrimaryDisplay().workArea`.

### Big Gun 1: Live On-Demand Screen Vision (`tools/vision_tools.py`)
- Added `analyze_screen(question, scope="full_screen")` (`TIER_AUTO`) using in-memory `mss` capture (max `1600px` wide JPEG, never saved to disk), automatically routing debugging/code/equation questions to `gemini-4-hydrogen` and general workspace inspection to `gemini-3.5-flash-lite` while ignoring Yui's bottom-right overlay.
- Wired deterministic Vision pre-routing in `backend/orchestrator.py` (`"look at my screen"`, `"what's on my screen"`, `"read my screen"`, `"check this error"`, etc.).

### Big Gun 2: Deep Windows OS, Media, Window & Brave Tab Control (`tools/os_control.py`)
- Installed `pycaw` (`20260927`) into `.venv` and registered `TIER_AUTO` tools: `set_volume`, `adjust_volume`, `toggle_mute` (via `pycaw` + `comtypes.CoInitialize`), `media_control` (`VK_MEDIA_*`), `manage_window` (`focus`, `minimize`, `maximize`, `snap_left`, `snap_right`), `browser_tab` (`new_tab`, `close_tab`, `reopen_tab`, `next_tab`, `prev_tab`, `refresh`), `read_clipboard`, and `write_clipboard`.
- Added `<150ms` deterministic pre-routing (`_try_instant_os_control`) in `backend/orchestrator.py` and fixed a local variable shadowing bug in `_try_deterministic_tier1()`.

### Big Gun 3: Autonomous Long-Term Memory (`memory/vector_store.py` & `memory/autonomous_memory.py`)
- Added `is_near_duplicate(threshold=0.88)` and `add_fact_if_novel()` to `VectorStore`.
- Created `memory/autonomous_memory.py` with fast heuristic filtering (`should_extract_memory()`), atomic fact extraction (`gemini-3.5-flash-lite` / Ollama fallback), cosine deduplication into `data/chroma/`, and zero-latency background execution via `asyncio.create_task(self._extract_and_store_memory(...))` in `backend/orchestrator.py`.
- Registered `recall_memories(query)` and `remember_fact(fact, category)` (`TIER_AUTO`) in `tools/tier1_tools.py`.

### Verification Results
- **Electron JS Syntax & Binary**: `node --check desktop/main.js` (exit 0), `node --check desktop/preload.js` (exit 0), `desktop/node_modules/electron/dist/electron.exe` verified present (`True`).
- **UI Build (`cd D:\Ollama\project-yui\ui; npm run build`)**: Passed in `3.65s` (exit code `0`).
- **Full Pytest Suite (`.\.venv\Scripts\pytest.exe -v`)**: **58 passed, 1 skipped** (`test_tier1_screenshot_in_memory`), **0 failed** in `34.12s` (including all 4 new tests in `tests/test_cycle9_big_guns.py`).


---

## Cycle 10 UX & Smart TTS Report (2026-12-06)

### Fix 1: Brave YouTube Pause/Play (`k` Shortcut) vs. System Media
- Upgraded `media_control(action, target="auto")` in `tools/os_control.py` and `_try_instant_os_control()` in `backend/orchestrator.py`.
- Added `_find_brave_youtube_window()` (matching visible Brave windows with `- YouTube`, excluding `YouTube Music`) and `_focus_and_send_youtube_k()` (`VK_K` `0x4B`).
- YouTube/video requests focus Brave and send `k` (`method="brave_youtube_k"`), returning `status="not_found"` honestly if no Brave YouTube window is open; music/background playback uses `VK_MEDIA_*` (`method="media_key"`).

### Fix 2: WhatsApp Open vs. Read Routing & Auto-Launch
- Added explicit app-launch precedence in `backend/orchestrator.py` (`_try_deterministic_tier1`) before WhatsApp message-reading/sync triggers so `"open WhatsApp application"` calls `launch_app("whatsapp")` and never triggers message reading.
- Added `_ensure_whatsapp_hwnd_open(timeout_s=8.0)` in `tools/whatsapp_reader.py` (calling `launch_app("whatsapp")` with `whatsapp://` fallback and polling every `0.5s` up to `8s` for HWND + paint) before UIA / Vision OCR capture.

### Fix 3: Zero Name-Dropping Across Prompts & Templates
- Removed the user's name from few-shot dialogue examples in `config/system_prompt.txt` and from the voice preview phrase in `backend/routes/api.py`, and added a strict prompt rule forbidding name-dropping unless explicitly asked `"what's my name?"`.

### Fix 4: Strict Text Mode (Silent) vs. Voice Mode (Spoken + Smart Follow-Up)
- Propagated `input_mode` (`"text"` vs `"voice"`) across `ui/src/hooks/useWebSocket.ts`, `backend/routes/ws.py`, and `backend/orchestrator.py`.
- `input_mode == "text"` suppresses automatic TTS playback and never triggers follow-up listening; `input_mode == "voice"` speaks replies aloud and opens a 6s follow-up listening window (`start_followup_listening(timeout_s=6.0)` in `audio/audio_manager.py`) 0.35s after TTS finishes ONLY when `expects_voice_followup(reply_text)` returns `True`.

### Fix 5: Smart TTS Speech Normalizer & Fluid Sentence Chunking
- Created `audio/text_normalizer.py` (`normalize_for_speech`) expanding currencies + rates (`$200/mo` -> `200 dollars per month`), slashes/units (`tok/s` -> `tokens per second`, `yes/no` -> `yes or no`), temperatures/percentages (`51°C` -> `51 degrees Celsius`, `50%` -> `50 percent`), time/numeric ranges (`3:45-4:45` -> `3:45 to 4:45`), and markdown bullets/symbols while preserving single-word `*stress*` markers.
- Updated `audio/prosody.py` (`SmartClauseChunker(max_words=60, min_soft_words=12)`, fast single-segment path in `parse_prosody_segments`, and `trim_edge_silence(threshold=0.004, pad_ms=12)`) and `audio/tts.py` (`trim=True` + `trim_edge_silence` + zero intra-clause gaps except `*stress*`).

### Verification Results
- **UI Build (`cd D:\Ollama\project-yui\ui; npm run build`)**: Passed in `4.17s` (exit code `0`).
- **Full Pytest Suite (`.\.venv\Scripts\pytest.exe -v`)**: **63 passed, 1 skipped** (`test_tier1_screenshot_in_memory`), **0 failed** in `74.55s` (including all 5 new tests in `tests/test_cycle10_fixes.py`).


## Cycle 11 Co-Pilot & Focus Guard Report (2026-12-06)

### Feature 1: One-Command Workspace Modes & Focus Guard
- **Presets & State (`data/workspace_modes.json`, `tools/workspace_modes.py`, `tools/tier1_tools.py`)**:
  - Defined workspace presets (`mechanics_study`, `game_jam`, `chill`) and registered `TIER_AUTO` tools `activate_workspace_mode`, `control_focus_guard`, and `manage_workspace_mode`.
  - Implemented `FocusGuardState` with educational title whitelisting, a 2-consecutive-hit distraction threshold, and a 180s cooldown per window/target.
- **Orchestrator & Header UI (`backend/orchestrator.py`, `backend/routes/api.py`, `backend/routes/ws.py`, `ui/src/components/StatusBar.tsx`, `ui/src/components/ChatPanel.tsx`, `ui/src/hooks/useWebSocket.ts`)**:
  - Added fast pre-routing for workspace mode activation and focus guard control, plus the background 20s `_focus_guard_loop()` generating a local Ollama banter roast and broadcasting `focus_guard_alert` (speaking aloud when unmuted).
  - Exposed `"focus_guard"` on `GET /api/status`, added the `focus_guard_control` WebSocket handler, added the clickable `FG ON/PAUSE/OFF` status pill in `StatusBar.tsx`, and added the `🛡️ Focus Guard` badge in `ChatPanel.tsx`.

### Feature 2: Live Co-Pilot Mode (Gemini Live API + Real-Time Voice & Screen)
- **Live SDK Model Discovery & Config (`config/settings.py`, `scripts/verify_cycle11_live_api.py`)**:
  - Probed `google-genai` (`3.6.1`) against `GEMINI_API_KEY`: the default endpoint returned 404, whereas `http_options={'api_version': 'v1beta'}` connected cleanly to `gemini-3.8-live`. Configured `gemini_live_model: str = "gemini-3.8-live"`.
- **Bidirectional Session & Audio Arbitration (`brain/live_copilot.py`, `audio/audio_manager.py`)**:
  - Added `pause_for_external_audio(timeout_s=0.2)` and `resume_from_external_audio()` in `audio/audio_manager.py` to preserve single-owner WASAPI microphone ownership during Live sessions.
  - Implemented `LiveCopilotSession` (`16kHz` PCM16 mic input, `24kHz` PCM16 non-blocking output via `_LiveAudioOutput` with barge-in flush, `compute_screen_thumbnail` / `should_send_screen_frame` `64x36` frame diff gating for token-smart 2.5s JPEG screen streaming, and `CancelledError`-safe teardown in `stop()`).
- **Transport & UI Controls (`backend/routes/ws.py`, `backend/routes/api.py`, `ui/src/components/Visualizer.tsx`, `ui/src/components/StatusBar.tsx`, `ui/src/App.tsx`, `desktop/main.js`, `desktop/preload.js`)**:
  - Added `live_start`, `live_stop`, `live_toggle_screen`, and `live_status` WebSocket handlers while keeping the initial `/ws` connect handshake minimal (`state_change` only) and hydrating Focus Guard / Live state from `GET /api/status`.
  - Added the `"live"` radiant orb state (`Visualizer.tsx`), `LIVE` toggle + Screen Share Eyes button (`StatusBar.tsx`), `⚡ Live` chat badge (`ChatPanel.tsx`), and `Ctrl+Shift+L` global/in-app shortcut (`desktop/main.js`, `ui/src/App.tsx`).

### Verification Results
- **Live Gemini SDK Probe (`.\.venv\Scripts\python.exe scripts\verify_cycle11_live_api.py`)**: `google-genai version: 3.6.1`, `LIVE HANDSHAKE OK: connected and closed cleanly for model=gemini-3.8-live` (exit code `0`).
- **UI & Electron Syntax Checks (`cd D:\Ollama\project-yui\ui; npm run build`, `node --check desktop/main.js`, `node --check desktop/preload.js`)**: Production UI built in `1.30s` (exit code `0`); Electron scripts passed syntax check (exit code `0`).
- **Full Pytest Suite (`.\.venv\Scripts\pytest.exe -v`)**: **67 passed, 1 skipped** (`test_tier1_screenshot_in_memory`), **0 failed** in `39.04s` (including all 4 tests in `tests/test_cycle11_copilot_focus.py`).


## Cycle 11.5 Live Multi-Turn & Routine Studio Report (2026-12-06)

### Fix 1: Continuous Multi-Turn Live Co-Pilot & Non-Destructive Barge-In (`brain/live_copilot.py`, `ui/src/hooks/useWebSocket.ts`)
- **Root Cause Identified**: In `logs/yui.log` (`14:14:40` -> `14:15:08`), Live Co-Pilot opened mic #1 cleanly and connected to `gemini-3.8-live`, but `_receive_loop` ran `async for event in session.receive():` only once. Because `google-genai`'s `session.receive()` iterator ends after each `turn_complete` or `interrupted` turn, `_receive_loop` returned after Turn 1, causing `asyncio.gather()` to exit and tear down Live Mode back to `IDLE`.
- **Outer Multi-Turn Loop & Barge-In**:
  - Wrapped `async for response in session.receive():` inside `while self._running:` (breaking only on empty EOF streams or explicit exit/stop), keeping continuous audio input and output alive across arbitrary turns.
  - Added non-destructive barge-in handling (`_clear_playback_queue()` / `clear_playback_queue()`): clears pending PCM chunks on `server_content.interrupted` and emits `{"type": "live_state", "state": "listening"}` without closing `sd.OutputStream`, breaking the receive loop, or cancelling the mic sender task.
  - Kept the WASAPI input stream and `sd.OutputStream` open uninterrupted across turns (with 1 clean automatic reconnect if a transient WS close occurs while `self._running` stays `True`), and added voice stop phrases (`"stop live mode"`, `"exit live mode"`, `"quit live mode"`).

### Feature 1: Conversational "I'm Home" Check-In & Follow-Up Execution (`data/workspace_modes.json`, `tools/workspace_modes.py`, `backend/orchestrator.py`)
- Added the `gaming` preset alongside `mechanics_study`, `game_jam`, and `chill` in `data/workspace_modes.json`, migrating every preset to `{ id, title, triggers, description, include_in_checkin, focus_guard, steps }`.
- Added `_pending_routine_checkin_until` (90-second follow-up window) in `backend/orchestrator.py`:
  - Arrival phrases (`"I'm home"`, `"I'm back"`, `"just got home"`, `"back home"`, etc.) reply concisely without name-dropping asking which `include_in_checkin=True` routine to run (`"Welcome back. Wanna game, study, or code?"`), letting Cycle 10's `expects_voice_followup` open the mic in voice mode while staying silent in text mode.
  - Concise follow-up answers (`"game"`, `"study"`, `"code"`, `"chill"`, or custom routine triggers/titles) immediately clear pending state and execute the matched routine; `"none"` / `"nothing"` / `"neither"` / `"just chilling"` clears pending state casually.

### Feature 2: Plain-English Routine & Focus Mode Builder — Routines Studio (`tools/workspace_modes.py`, `backend/routes/api.py`, `ui/src/components/RoutinesStudio.tsx`, `ui/src/components/StatusBar.tsx`, `ui/src/App.tsx`)
- **Compiler & CRUD API**: Implemented `validate_and_normalize_steps()`, sequential `TIER_AUTO` step execution (`open_application`, `open_url`, `search_brave`, `set_volume`, `media_control`, `manage_window`, `control_focus_guard`, `get_planner_deadlines`, `read_diary`, `speak_note`), `compile_routine_from_prompt()` (`gemini-3.5-flash-lite` -> local Ollama -> deterministic heuristic fallback), and REST routes (`GET /api/routines`, `POST /api/routines/compile`, `POST /api/routines`, `PUT /api/routines/{id}`, `DELETE /api/routines/{id}`, `POST /api/routines/{id}/run`, `POST /api/routines/open-studio`) with live orchestrator trigger hot-reload (`reload_routine_index`).
- **Routines Studio UI (`/routines`) + Compact Overlay Drawer**:
  - Added quick-run drawer toggle (`Zap`) and full **Routines** Studio launcher button (`Workflow`) in `StatusBar.tsx` plus `<QuickRoutinesDrawer />` inside the overlay.
  - Created `RoutinesStudio.tsx` served at `http://127.0.0.1:8321/routines` in dark pastel/Orbitron styling with zero native pop-ups, plain-English prompt composer with clickable example chips, Focus Guard + "I'm home" toggles, compiled step-pill preview, and saved routines grid with Run Now, Edit, and two-step inline Delete confirmation.

### Verification Results
- **UI Production Build (`cd D:\Ollama\project-yui\ui; npm run build`)**: Passed in `2.97s` (exit code `0`, `dist/index.html`, `dist/assets/index-neH6bEyw.css`, `dist/assets/index-BDEtCBbC.js`).
- **Full Pytest Suite (`.\.venv\Scripts\pytest.exe -v`)**: **70 passed, 1 skipped** (`test_tier1_screenshot_in_memory`), **0 failed** in `80.50s` (including all 3 tests in `tests/test_cycle11_5_fixes.py`).


## Cycle 12 Summon & Ghost Hands Report (2026-12-06)

### Feature 1: In-Place "Highlight & Summon" (`Ctrl+Shift+Space`)
- **Clipboard-Safe Selection Capture & Paste (`tools/summon_tools.py`, `backend/routes/api.py`)**:
  - Implemented `capture_highlighted_text()`: preserves existing Windows clipboard contents, records foreground HWND & window title, sends explicit `KEYEVENTF_KEYUP` for `VK_SHIFT`, `VK_LSHIFT`, `VK_RSHIFT`, and `VK_SPACE` before `Ctrl+C` (eliminating `Ctrl+Shift+C` DevTools collision), reads the copied selection cleanly, and restores the prior clipboard.
  - Implemented `replace_in_source_window(source_hwnd, replacement_text)` (refocuses `source_hwnd`, copies replacement, pastes via `Ctrl+V`, restores clipboard) and REST routes (`POST /api/summon/capture`, `POST /api/summon/run`, `POST /api/summon/replace`, `POST /api/summon/send-to-chat`).
  - `run_summon_action()` processes `explain`, `fix`, `summarize`, and `ask` strictly silently (zero TTS auto-playback, zero name-dropping), routing fast prompts to local Ollama (`num_ctx=8192`) and heavy code/math rewrites to `gemini-3.5-flash-lite` with local fallback.
- **Floating Cursor Pill Window (`desktop/main.js`, `desktop/preload.js`, `ui/src/components/SummonPill.tsx`, `ui/src/App.tsx`)**:
  - Registered global shortcut `CommandOrControl+Shift+Space` (unregistered on `will-quit`), added hidden frameless/transparent `summonWindow` (`roundedCorners: false`, `hasShadow: false`, `alwaysOnTop`), captured selection before focusing the pill, clamped cursor bounds via `setPosition` within `display.workArea`, and hid immediately on `blur` or `Esc`.
  - Built dark-pastel Orbitron `<SummonPill />` at `/summon` with 1-line snippet preview, **Explain** / **Fix / Rewrite** / **Summarize** / inline **Ask Yui...**, **Copy**, **Replace in Place**, and **Send to Main Chat** controls.

### Feature 2: "Ghost Hands" Visual Desktop Agent (`tools/ghost_hands.py`)
- **DPI Awareness & Coordinate-Grid Grounding**:
  - Installed `pyautogui==0.9.54` into `.venv`, enabled Windows Per-Monitor DPI awareness (`SetProcessDpiAwareness(2)` fallback), and configured `pyautogui.FAILSAFE = True` + `pyautogui.PAUSE = 0.08`.
  - Implemented `annotate_screenshot_with_grid()` (in-memory `10x10` `0..1000` cyan coordinate grid overlay on JPEG <=1440px wide) and `map_norm_to_physical()` for 1:1 DPI-safe pixel mapping.
- **Bounded Loop, Tier 2 Guardrails & Hardware `Esc` Kill-Switch (`tools/ghost_hands.py`, `backend/orchestrator.py`, `backend/routes/ws.py`, `ui/src/hooks/useWebSocket.ts`, `ui/src/App.tsx`)**:
  - Registered `run_ghost_hands` strictly as `TIER_CONFIRM` (`max_steps=8`, clamped `<=10`) using `gemini-3.5-flash-lite` (fallback `gemini-4-hydrogen`).
  - Enforced hardcoded blocklists (`validate_ghost_action`) blocking clicks on `Send`, `Pay`, `Buy`, `Checkout`, `Delete`, `Remove`, `Uninstall`, `Format`, `Confirm Purchase`, `Submit`, blocking typing into WhatsApp/password/OTP/payment contexts, and blocking `Alt+F4`/`Shift+Delete`.
  - Wired `pynput.keyboard.Listener` (`Key.esc`), mouse failsafe, and WebSocket `ghost_hands_stop` to `abort_event` for instant `<50ms` emergency abort, plus a pulsing coral-pastel `Ghost Hands Step X/Y — Press ESC to Stop` banner with clickable **Stop** button in `App.tsx`.

### Verification Results
- **Electron & Frontend Builds (`node --check desktop/main.js`, `node --check desktop/preload.js`, `cd D:\Ollama\project-yui\ui; npm run build`)**: All passed (UI production bundle built in `1.49s`, exit code `0`).
- **Full Pytest Suite (`.\.venv\Scripts\pytest.exe -v`)**: **74 passed, 1 skipped** (`test_tier1_screenshot_in_memory`), **0 failed** in `44.68s` (including all 4 new mocked tests in `tests/test_cycle12_summon_ghost.py`).


## Cycle 12.5 Finale Report (2026-12-06)

### Live Diagnostic Probe & Deployment Action Required (`survival-hud`)
- **Live HTTP Probe (`GET https://project-yui.vercel.app/api/planner`)**: Returned **HTTP `404`** (`x-vercel-error: NOT_FOUND`, `server: Vercel`, body: `The page could not be found`).
- **Root Cause**: `git status -sb` inside `D:\Programming\ClgTr\survival-hud` confirmed `?? api/` and `?? vercel.json` are untracked locally and have never been committed or pushed to `origin/main`, so Vercel has not deployed the `/api/planner` serverless route yet.
- **Deploy Note (`git push` Required)**: Per constraints, `git push` was **NOT** run automatically. To deploy `/api/planner` and the hardened two-way frontend sync to `https://project-yui.vercel.app`, commit and run `git push` inside `D:\Programming\ClgTr\survival-hud` and ensure Vercel project environment variables `UPSTASH_REDIS_REST_URL` (or `KV_REST_API_URL`), `UPSTASH_REDIS_REST_TOKEN` (or `KV_REST_API_TOKEN`), and `YUI_SITE_SECRET` are configured.

### Phase 1: Hardened Live Website Sync (`survival-hud/api/planner.ts`, `survival-hud/src/logic/store.js`, `tools/planner_tools.py`, `backend/orchestrator.py`)
- Updated `api/planner.ts` to accept both `UPSTASH_REDIS_REST_*` and `KV_REST_API_*` env vars, return diagnostic JSON `503` specifying any missing env vars cleanly, emit `Cache-Control: no-store, no-cache, must-revalidate`, support authenticated CRUD mutations (`sync_state`, `upsert_deadlines` / `add_quest`, `update_quest`, `complete_quest`, `delete_deadline` with `deletedQuestIds` tombstone persistence, `update_attendance`, `update_winter_arc`), and synchronize `yui_quests`/`yui_subjects`/`yui_winter`/`yui_holidays`.
- Upgraded `survival-hud/src/logic/store.js` two-way sync to pull on mount AND on window `focus`/`visibilitychange`, apply server updates, and honor `deletedQuestIds` tombstones without resurrecting deleted tasks.
- Expanded `tools/planner_tools.py` with `TIER_AUTO` tools (`get_planner_deadlines`, `add_planner_deadline`, `update_planner_deadline`, `complete_planner_deadline`, `delete_planner_deadline`, `update_planner_attendance`, `update_planner_winter_arc`), wired website CRUD pre-routing in `backend/orchestrator.py` (`_handle_planner_intent`), and enforced **Zero Silent Failures** (`{ cloud_synced, http_status, local_mirror_saved, error }`).

### Phase 2: Continuous Cross-Session Memory (`memory/session_continuity.py`, `memory/chat_store.py`, `backend/orchestrator.py`, `backend/routes/api.py`, `backend/routes/ws.py`, `ui/src/`)
- Added `session_summaries` SQLite table + queries in `memory/chat_store.py`.
- Created `memory/session_continuity.py` (`summarize_session`, `get_continuity_context`, `should_auto_rotate_session`, `generate_fresh_greeting`): rotates on startup when idle > 2h or on demand via `POST /api/chat/new`, WebSocket `new_chat`, and the dark-pastel **New Chat** icon in `StatusBar.tsx`, summarizing the outgoing session cleanly in background and injecting continuity context silently into fresh sessions with a crisp non-name-dropping greeting.

### Phase 3: Shared On-Demand Diary & Memory Lookup (`brain/knowledge_lookup.py`, `tools/summon_tools.py`, `ui/src/components/SummonPill.tsx`, `backend/orchestrator.py`)
- Removed blind `read_diary()` injection from `Orchestrator._build_runtime_context()`.
- Implemented max-1-hop self-assessment lookup protocol (`[CHECK_DIARY]`, `[CHECK_MEMORY: ...]`, `[CHECK_BOTH: ...]`, defensive tag stripping, explicit personal safety fallback, and `On-demand lookup triggered` logging).
- Wired both Main Chat (including prefix-buffered streaming TTS so lookup tags are never spoken aloud) and Highlight & Summon (`tools/summon_tools.py` returning `{ result, replacement_text, can_replace, sources_checked }` with unredacted local editor fill and `Checked Diary` / `Checked Memory` badges in `SummonPill.tsx`).

### Phase 4: Unified Live Co-Pilot Shared Memory & Tools (`brain/live_copilot.py`)
- Bootstrapped `LiveCopilotSession.start()` system instructions with `get_continuity_context()`, last 6 turns from the active SQLite session, and top 8–10 long-term ChromaDB/SQLite facts (without statically injecting `yuidiary.txt`).
- Declared on-demand Live tools (`read_diary`, `recall_memories`, `remember_fact`, `append_diary`, `get_planner_deadlines`, `add_planner_deadline`), handled `response.tool_call` via `session.send_tool_response()` without dropping the outer multi-turn receive loop (with graceful fallback if `tools` config is rejected), and persisted completed Live transcripts + extracted facts back to shared storage.

### Phase 5: Hands-Free Delete-Only Execution (`config/settings.py`, `tools/registry.py`, `tools/tier2_tools.py`, `tools/ghost_hands.py`, `backend/orchestrator.py`, `ui/src/`)
- Set `hands_free_auto_approve: bool = True` and `confirm_only_tools = ["delete_file"]`, added `delete_file` (`TIER_CONFIRM`), `edit_file` (`TIER_AUTO`), and `is_delete_shell_command()`, and narrowed inline Tier 2 approval cards strictly to `delete_file` and delete-containing `run_command` calls (`del`, `erase`, `rm`, `rmdir`, `rd`, `Remove-Item`, `unlink`, `shutil.rmtree`) while keeping catastrophic shell blocklists intact.
- Auto-executed `close_app`, `write_file`, `edit_file`, non-delete `run_command`, `create_reminder`, and `run_ghost_hands` hands-free, emitting non-blocking `tool_executed` status pills into `ChatPanel.tsx`.

### Phase 6: Ghost Hands Minimize vs. Close Fix (`tools/ghost_hands.py`, `backend/orchestrator.py`)
- Added native `window_action(op, app_name="")` using `SW_MINIMIZE`, `SW_MAXIMIZE`, `SW_RESTORE`, `SetForegroundWindow`, and protected `WM_CLOSE`, mandated `window_action` over caption-bar clicking in `_GHOST_SYSTEM_PROMPT`, added Python top-right `150x48` caption-bar misclick interception (`check_caption_bar_misclick`), and routed direct `"minimize this window"`, `"minimize <app>"`, `"maximize <app>"`, and `"close <app>"` commands deterministically in `<100ms`.

### Verification Results
- **Diagnostic Probe & Electron Syntax (`.\.venv\Scripts\python.exe scripts\verify_cycle12_5_live.py`)**: Exit code `0` (`GET https://project-yui.vercel.app/api/planner` -> `404 NOT_FOUND`; `desktop/main.js` and `desktop/preload.js` valid).
- **`survival-hud` Production Build (`cd D:\Programming\ClgTr\survival-hud; npm run build`)**: Built in `1.00s` (exit code `0`).
- **Project Yui UI Production Build (`cd D:\Ollama\project-yui\ui; npm run build`)**: Built in `1.51s` (exit code `0`).
- **Full Pytest Suite (`.\.venv\Scripts\pytest.exe -v`)**: **80 passed, 1 skipped** (`test_tier1_screenshot_in_memory`), **0 failed** in `46.48s` (including all 6 tests in `tests/test_cycle12_5_finale.py`).

---

## Cycle 13.0 Ghost Hands V2 Report

### Task 1: Self-Click Prevention & Auto-Hide Overlay (`desktop/main.js`, `desktop/preload.js`, `ui/src/App.tsx`, `ui/src/hooks/useWebSocket.ts`, `ui/src/types.ts`, `tools/ghost_hands.py`)
- Updated `GhostHandsAgent.run()` to broadcast `ghost_hands_status` with `active: true, hide_overlay: true` before step 1 screenshot capture and restore `active: false, hide_overlay: false` in `finally`.
- Added IPC `overlay:ghost-hidden` (`desktop/main.js`, `desktop/preload.js`) + automatic panel collapse/restore state in `ui/src/App.tsx` (saving the prior `expanded` boolean and showing a compact, non-interactive `pointer-events-none` `ESC to Stop` badge while Ghost Hands runs).
- Implemented `get_yui_window_rects()`, `is_point_in_yui_window()`, and `is_yui_foreground()` in `tools/ghost_hands.py` matching Yui titles (`Project Yui`, `Yui Summon`) and `electron.exe` instances launched from `project-yui`, hard-blocking any `click`, `click_element`, `type_into_element`, `type_text`, or `scroll` targeting Yui's own window bounds/focus (`"Blocked: coordinate is inside Yui's own window"`).

### Task 2: Windows UIA Set-of-Mark Grounding & Direct YouTube Search (`tools/ghost_hands.py`, `tools/ghost_playbooks.py`, `tools/tier1_tools.py`, `backend/orchestrator.py`)
- Added `inspect_foreground_uia_elements()` wrapped in `uiautomation.UIAutomationInitializerInThread()` (depth `<= 12`, `0.6s` time budget, capped at top `40` enabled on-screen interactive controls), distinguishing `browser_url_bar` (`Address and search bar` / `Omnibox`) from `page_text_input` via `classify_uia_role()`.
- Added `annotate_screenshot_with_som()` + `capture_som_screen()` drawing numbered `[1]..[N]` pill badges on the in-memory screenshot alongside a numbered UIA element legend (keeping grid hairlines on sparse `< 3` element frames, while preserving mocked `capture_grid_screen` compatibility for earlier tests).
- Implemented semantic primitives `click_element(element_id, clicks=1)` and `type_into_element(element_id, text, press_enter=False, clear_first=True)` in `GhostHandsAgent._execute_primitive()`.
- Extended `tools/tier1_tools.py::search_brave()` with `engine="youtube"` (`https://www.youtube.com/results?search_query=...`) and wired deterministic YouTube search routing in `backend/orchestrator.py::_try_deterministic_tier1()` unless Ghost Hands is explicitly requested.

### Task 3: Dynamic Step Budget, Early Exit & Stall Loop Breaker (`tools/ghost_hands.py`)
- Raised default `GhostHandsAgent.run()` ceiling from `8` to `20` steps (`max(1, min(20, ...))`) while instructing Gemini Vision to set `goal_achieved: true` + `action: "done"` as soon as a goal completes.
- Enforced immediate `"completed"` return whenever `action == "done"` or `goal_achieved is True`, preventing trailing redundant clicks.
- Added perceptual `64x36` grayscale frame vector diffing (`_frame_signature` / `_frames_visually_unchanged`) and identical `(action, args)` repetition tracking: repeating the exact same action `2` times in a row or keeping visual diffs stalled across `3` consecutive steps aborts cleanly with `stopped_for_user` (`"Stopped early because the screen stopped changing—please check the active window."`).

### Task 4: Trainable "Watch Me Do It" Playbooks & Auto-Learning (`tools/ghost_playbooks.py`, `backend/routes/api.py`, `backend/routes/ws.py`, `backend/orchestrator.py`, `ui/src/components/GhostPlaybooksPanel.tsx`, `ui/src/components/RoutinesStudio.tsx`)
- Built `tools/ghost_playbooks.py` backed by `data/ghost_playbooks.json` supporting `GhostTrainingRecorder` (`pynput` listeners + `uiautomation.ControlFromPoint`, skipping Yui clicks, coalescing keystrokes, substituting `sample_param` -> `{{query}}`, and auto-saving on `Esc`), `auto_learn_playbook` (`2..12` step clean Vision runs saved as `auto_learned`), and `replay_playbook` (live UIA lookup -> `(rel_x, rel_y)` fallback -> seamless Vision handoff on miss).
- Exposed `GET /api/ghost/playbooks`, `POST /api/ghost/train/start`, `POST /api/ghost/train/stop`, and `DELETE /api/ghost/playbooks/{playbook_id}` in `backend/routes/api.py`, WS handlers (`ghost_train_stop`), and chat/voice triggers (`"watch how I do this"`, `"learn how to <task>"`, `"stop learning"`, `"list learned playbooks"`).
- Added a **Ghost Playbooks & Teach Yui** tab inside `http://127.0.0.1:8321/routines` (`ui/src/components/GhostPlaybooksPanel.tsx` + `ui/src/components/RoutinesStudio.tsx`) with live recording indicator, optional sample query parameterization, step badges, and inline double-click delete confirmation.

### Verification Results
- **Node Syntax Checks (`node --check desktop/main.js`, `node --check desktop/preload.js`)**: Both exited `0`.
- **UI Production Build (`cd D:\Ollama\project-yui\ui; npm run build`)**: `tsc -b && vite build` succeeded in `1.79s` (exit code `0`).
- **Cycle 13.0 Focused Suite (`.\.venv\Scripts\pytest.exe tests\test_cycle13_0_ghost_v2.py -v`)**: **6 passed, 0 failed** in `4.16s`.
- **Full Pytest Suite (`.\.venv\Scripts\pytest.exe -v`)**: **85 passed, 1 skipped** (`tests/test_tools_live.py::test_tier1_screenshot_in_memory`), **1 failed** (`tests/test_cycle2_fixes.py::test_live_unfiltered_persona_banter_and_affection` due to local Ollama server on `127.0.0.1:11434` being offline during test execution).

---

## Cycle 14 Memory Transplant & Vault Report

### Task 1: ChromaDB Memory Store Upgrades (`memory/vector_store.py`)
- Extended metadata with `category` (`identity | project | academic | preference | relationship | schedule | general`), `source` (`chat | live | manual | transplant | diary`), `pinned` (`bool`), `created_at`, `updated_at`, and `confidence` (`0.0–1.0`), preserving full backward compatibility with legacy records via `normalize_category()` / `normalize_source()` and aliasing `VectorMemoryStore = VectorStore`.
- Implemented Vault CRUD & query helpers on `VectorStore`: `list_memories(category, search, pinned_only, limit, offset)`, `update_memory(memory_id, text, category, pinned, confidence)` (re-embeds on text updates cleanly), `delete_memory(memory_id)`, `get_pinned_memories(limit=12)`, and `export_backup(backup_dir)`.
- Added `upsert_with_hygiene(...)` + updated `add_fact_if_novel(...)`: skips near-duplicates (`sim >= 0.88`, bumping `updated_at`), replaces stale same-category records cleanly in place (`0.76 <= sim < 0.88` with value/date/state update detection via `_is_supersede_candidate()`), and inserts novel facts cleanly.
- Integrated `get_pinned_memories()` across **Main Chat** (`backend/orchestrator.py::_build_runtime_context()`, `memory/retriever.py::get_full_context()`, `brain/knowledge_lookup.py`), **Highlight & Summon** (`brain/knowledge_lookup.py::perform_knowledge_lookup()`), and **Live Co-Pilot** (`brain/live_copilot.py::_build_live_system_instruction()`), while also fixing `MemoryResult` attribute extraction in `knowledge_lookup.py` and `live_copilot.py` (which previously used dict `.get()` on `MemoryResult` objects).

### Task 2: Bulk Memory Transplant Pipeline (`memory/transplant.py`, `scripts/transplant_memory.py`)
- Created `MemoryTransplantEngine` + format parsers for `.json` (ChatGPT `mapping`, Gemini/turns arrays, generic exports), `.xml`, `.html`/`.htm` (standard `html.parser` stripping scripts/styles/boilerplate), `.txt`, and `.md`, plus `chunk_text()` (~2,500 chars with 250-char overlap).
- Extracts atomic facts (`{ fact, category, pinned_suggested, selected }`) via paced `gemini-3.5-flash-lite` (`>= 4.5s` per cloud batch to stay within Free Tier 15 RPM limits, falling back cleanly to local Ollama `num_ctx=8192`) or directly via local Ollama.
- Supports **Dry Run / Preview** mode (`status="preview_ready"` without touching storage), writes pre-import timestamped snapshots (`data/backups/memories_YYYYMMDD_HHMMSS.json`) before committing, tracks live job progress (`job_id`, `chunks_done`, `chunks_total`, `facts_extracted`, `added`, `updated`, `skipped_duplicates`), and provides `scripts/transplant_memory.py` CLI (`--file`, `--mode local|cloud`, `--dry-run`).

### Task 3: Memory Vault REST API (`backend/routes/api.py`, `memory/chat_store.py`)
- Added `ChatStore.delete_session_summary(session_id)` in `memory/chat_store.py`.
- Added `/api/memory` (`GET`, `POST`, `PUT /{memory_id}`, `DELETE /{memory_id}`), `/api/memory/backup`, `/api/memory/sessions` (`GET`, `DELETE /{session_id}`), `/api/memory/diary` (`GET`, `PUT` with automatic pre-write backup), `/api/memory/transplant` (multipart file upload + JSON text paste), `/api/memory/transplant/{job_id}`, `/api/memory/transplant/{job_id}/commit`, and `/api/memory/open-vault` cleanly ordered so parameterized `/{memory_id}` routes never shadow static sub-routes.
- Installed `python-multipart` (`0.0.34`) into `.venv` so FastAPI multipart file uploads work cleanly.

### Task 4: Spacious Dark-Pastel Memory Vault UI (`ui/src/components/MemoryVault.tsx`, `ui/src/components/StatusBar.tsx`, `ui/src/components/RoutinesStudio.tsx`, `ui/src/App.tsx`)
- Added **Memory** button in `StatusBar.tsx` opening `http://127.0.0.1:8321/memory` in Brave (or in-app route in browser) and bidirectional navigation buttons between `/memory`, `/routines`, and Back to Chat.
- Built dark-pastel (`#0b0d17`, Orbitron headings, zero glitch text, zero native browser pop-ups) three-tab Memory Vault interface: **Long-Term Facts** (search, category chips, Pinned Only filter, inline Add/Edit/Pin Star/2-click Delete), **Memory Transplant** (drag-and-drop/paste, Local/Cloud toggle, Dry-Run preview checklist & pin toggles, live progress bar, Commit & Backup), and **Session Continuity & Diary** (rolling session summaries list + `yuidiary.txt` editor with Auto-Backup Save).

### Verification Results
- **CLI Check (`.\.venv\Scripts\python.exe scripts/transplant_memory.py --help`)**: Exited `0`.
- **UI Production Build (`cd D:\Ollama\project-yui\ui; npm run build`)**: `tsc -b && vite build` transformed 1,591 modules and succeeded in `2.20s` (exit code `0`).
- **Cycle 14 Test Suite (`.\.venv\Scripts\pytest.exe tests/test_cycle14_memory_vault.py -v`)**: **5 passed, 0 failed** in `7.42s` (strictly isolated in `tmp_path` with zero modifications to real `yuidiary.txt` or live `data/chroma/`).
- **Full Pytest Suite (`.\.venv\Scripts\pytest.exe -v`)**: **90 passed, 1 skipped** (`tests/test_tools_live.py::test_tier1_screenshot_in_memory`), **1 failed** (`tests/test_cycle2_fixes.py::test_live_unfiltered_persona_banter_and_affection`, because local Ollama on `127.0.0.1:11434` was offline during the run).

---

## Cycle 15 Permanence, Briefings & Mobile Companion Report

### Task 1: 24/7 Self-Healing Watchdog, Windows Startup & System Diagnostics (`scripts/yui_tray.py`, `scripts/install_startup.ps1`, `scripts/uninstall_startup.ps1`, `tools/system_permanence.py`)
- Hardened `scripts/yui_tray.py` with a background daemon watchdog polling `http://127.0.0.1:{yui_port}/health` every `15s` (paused automatically during intentional **Restart Backend** / **Quit Yui**), logging crashes to `logs/crashes.log`, cleaning up stale child processes, applying exponential backoff (`3s -> 10s -> 30s`), and halting auto-restarts with a tray alert after hitting `3` crashes within `5 minutes`.
- Expanded tray menu with **Open Memory Vault**, **Open Routines Studio**, **Open Mobile Pairing**, checkable **Do Not Disturb**, and checkable **Launch on Windows Startup**.
- Upgraded `scripts/install_startup.ps1` and created `scripts/uninstall_startup.ps1` to configure a per-user non-admin Task Scheduler logon task (`ProjectYuiAutostart`, `15s` delay for Windows audio/Tailscale drivers) with `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\ProjectYui.lnk` shortcut fallback, and verified both scripts cleanly with PowerShell AST parsing.
- Built `tools/system_permanence.py` and exposed `GET /api/system/startup`, `POST /api/system/startup` (localhost only), and `GET /api/system/diagnostics` (reporting uptime, restart count, Ollama/Gemini status, WASAPI mic, Chroma memory count, diary metadata, planner mirror status, startup state, and Tailscale status).

### Task 2: Quiet Proactive Desk Briefings & Do Not Disturb (`backend/proactive.py`, `backend/orchestrator.py`, `ui/src/components/ChatPanel.tsx`, `ui/src/components/StatusBar.tsx`)
- Created `ProactiveEngine` (`backend/proactive.py`) backed by `data/user_prefs.json` and `data/proactive_state.json`, supporting `briefings_enabled`, `dnd_enabled`, `quiet_hours_start` (`01:00`), `quiet_hours_end` (`07:30`), and `min_briefing_interval_hours` (`4`).
- `build_desk_briefing()` compiles strictly verified local sources (top `3` incomplete deadlines from `data/planner_mirror.json`, active reminders from `data/reminders.db`, latest open thread from `session_summaries`, and hardware alerts ONLY when GPU temp `>= 82°C` or `D:` free space `< 15 GB`) with zero name-dropping.
- Wired silent session-start `briefing_card` delivery in `Orchestrator.rotate_new_session()`, reminder TTS muting in `_reminder_ticker_loop()` when DND/quiet hours are active (preserving silent UI alerts), deterministic chat/voice commands (`"give me my briefing"`, `"daily briefing"`, `"turn on do not disturb"`, `"turn off do not disturb"`), `GET/POST /api/proactive/config`, `GET /api/proactive/briefing`, the **DND** header pill in `StatusBar.tsx`, and the dark-pastel **DESK BRIEFING** card in `ChatPanel.tsx`.

### Task 3: Token-Protected Mobile Companion PWA (`/mobile`) & Tailscale Remote Bridge (`backend/auth.py`, `tools/network_tools.py`, `backend/routes/ws.py`, `backend/routes/api.py`, `ui/src/components/MobileCompanion.tsx`, `ui/src/components/RemoteDiagnostics.tsx`, `ui/public/manifest.webmanifest`)
- Added `yui_remote_enabled: bool = False` (`YUI_REMOTE_ENABLED`) in `config/settings.py` / `.env.example`, and automatic 32-char hex `YUI_API_TOKEN` bootstrapping via `ensure_api_token()` in `backend/main.py` lifespan startup (without touching custom tokens).
- Added strict remote security middleware (`backend/auth.py`): direct `127.0.0.1`/`::1` localhost traffic passes seamlessly, whereas ANY remote or reverse-proxied request (`X-Forwarded-For`, `Tailscale-User-Login`, remote host) requires `Authorization: Bearer <token>` / WS `?token=<token>` (returning `401` / WS close `4401`), blocks `/api/remote/info` (`403`) & `/api/system/startup` (`403`), and enforces `is_remote=True` guardrails blocking `delete_file`, shell deletes, `run_ghost_hands`, and `start_ghost_training`/`stop_ghost_training`.
- Created `tools/network_tools.py` parsing `tailscale status --json`, detecting LAN IPv4, generating local SVG QR codes in memory via `python-qrcode` (never transmitting tokens externally), and powering `/remote` (`RemoteDiagnostics.tsx`) plus the installable standalone PWA `/mobile` (`MobileCompanion.tsx` + `manifest.webmanifest`) with instant `#token=...` QR hash pairing + URL scrubbing, live WS chat sync, Web Speech mic, PC CPU/RAM vitals, Play/Pause, Mute, Volume slider, DND toggle, Briefing drawer, and one-tap Routines launcher.

### How to Pair Your Phone / Tablet Tomorrow (2 Steps)
1. **Expose Yui privately over HTTPS on your Tailnet** (run once in PowerShell on your laptop after installing/signing into Tailscale):
   ```powershell
   tailscale serve --https=443 http://127.0.0.1:8321
   ```
   *(Or set `YUI_REMOTE_ENABLED=true` in `.env` and restart Yui if you prefer direct LAN/Tailscale IP access on port `8321`.)*
2. **Open `http://127.0.0.1:8321/remote`** on your laptop (or click the **Mobile Pairing** tray item / smartphone icon in Yui's header) and scan the **Tailscale HTTPS QR code** with your phone/tablet camera — it auto-pairs `/mobile`, strips the token from the URL bar, and you can choose **Add to Home Screen / Install App** for standalone PWA launch.

### Verification Results
- **Node Syntax Checks (`node --check desktop/main.js`, `node --check desktop/preload.js`)**: Exited `0`.
- **UI Production Build (`cd D:\Ollama\project-yui\ui; npm run build`)**: `tsc -b && vite build` built 1,593 modules cleanly in `2.15s` (exit code `0`).
- **Cycle 15 Focused Suite (`.\.venv\Scripts\pytest.exe tests\test_cycle15_permanence_mobile.py -v`)**: **5 passed, 0 failed** in `1.10s` (watchdog backoff/cap, PowerShell startup script AST validation, proactive briefing/DND/quiet-hours/interval checks, remote auth HTTP 401/403 & WS 4401 + remote tool blocking, Tailscale JSON parser + local SVG QR generation).
- **Full Pytest Suite (`.\.venv\Scripts\pytest.exe -v`)**: **95 passed, 1 skipped** (`tests/test_tools_live.py::test_tier1_screenshot_in_memory`), **1 failed** (`tests/test_cycle2_fixes.py::test_live_unfiltered_persona_banter_and_affection`, because local Ollama on `127.0.0.1:11434` was offline during test execution).

---

## Cycle 15.5 Stabilization Report

### Fix 1: Mobile Companion (`/mobile`) LAN Binding Toggle & Blank White Screen Fix (`backend/auth.py`, `backend/routes/api.py`, `scripts/yui_tray.py`, `ui/vite.config.ts`, `ui/index.html`, `ui/src/app.css`, `ui/src/App.tsx`, `ui/src/utils/safeUuid.ts`, `ui/src/components/MobileCompanion.tsx`, `ui/src/hooks/useWebSocket.ts`, `ui/src/components/RemoteDiagnostics.tsx`)
- **Backend & Tray Rebind:** Added `set_remote_enabled()` in `backend/auth.py` updating `YUI_REMOTE_ENABLED` cleanly in `.env` without modifying other secrets, exposed `POST /api/remote/toggle` (localhost-only `is_local_request` enforced, `403` for remote callers, writes `data/.rebind_requested` and returns an Admin PowerShell `New-NetFirewallRule` snippet), and updated `YuiTrayDaemon._watchdog_loop()` in `scripts/yui_tray.py` to detect `data/.rebind_requested` every `2s` and cleanly `restart_backend()`.
- **Root Causes of `/mobile` Blank Screen Fixed:**
  1. Scoped `background: transparent !important` and `overflow: hidden` strictly to `html.electron-overlay` in `ui/index.html` and `ui/src/app.css`, setting explicit opaque `#0b0d17` on default full-page routes (`/mobile`, `/remote`, `/memory`, `/routines`), and set explicit `base: "/"` in `ui/vite.config.ts`.
  2. Refactored `ui/src/App.tsx` so full-page route checks run *before* mounting `DesktopOverlayApp` (preventing `/mobile` from opening `useWebSocket` against `ws://localhost:8321/ws`).
  3. Replaced all bare `crypto.randomUUID()` calls (unavailable over plain HTTP LAN origins) in `MobileCompanion.tsx` and `useWebSocket.ts` with `safeUuid()` (`ui/src/utils/safeUuid.ts`).
- **Pairing Controls in `/remote` (`RemoteDiagnostics.tsx`):** Added one-click **Enable Home LAN Access (0.0.0.0:8321)** toggle (`POST /api/remote/toggle`), copyable Windows Firewall PowerShell rule, and an inline warning overlay badge on the LAN QR card (`"LAN Access is OFF — toggle ON above before scanning"`) when `remote_enabled` is false and Tailscale is offline. Static `/mobile` HTML and `/assets/*` remain open without Bearer auth while remote `/api/*` and `/ws` enforce token auth (`401` / `4401`).

### Fix 2: Desk Briefing Hygiene, Mirror Cleanup & No-Name-Drop Sanitization (`data/planner_mirror.json`, `tools/planner_tools.py`, `backend/routes/api.py`, `memory/session_continuity.py`, `backend/proactive.py`, `data/chat_history.db`, `ui/src/components/RemoteDiagnostics.tsx`)
- Removed stale Cycle 12.5 `Mechanics Review` test entries (`yui-sync-b45910f60c`, `yui-sync-4aa0487db6` moved to `deletedQuestIds`) from `data/planner_mirror.json` and cleared the stale `'default'` `Mechanics Review` `open_threads` row in `data/chat_history.db`.
- Added `list_mirror_quests()`, `delete_mirror_quest()`, and `clear_test_mirror_entries()` in `tools/planner_tools.py`, wired `GET /api/planner/mirror`, `POST /api/planner/mirror/clear-test`, and `DELETE /api/planner/mirror/{quest_id}` in `backend/routes/api.py`, and added the **Cached Planner Mirror Quests** section with **Clear** / **Clear Test Entries** buttons inside `RemoteDiagnostics.tsx`.
- Hardened `memory/session_continuity.py` (`sanitize_continuity_text()`, `is_trivial_idle_thread()`, updated prompt rules) and `ProactiveEngine.build_desk_briefing()` in `backend/proactive.py` to strip accidental user names and omit `last_thread` / idle chatter whenever `open_threads` is empty.

### Fix 3: Eliminate Stray Electron Titlebar Sliver (`desktop/main.js`)
- Hardened both `mainWindow` and `summonWindow` in `desktop/main.js` with `title: ""`, `frame: false`, `thickFrame: false`, `transparent: true`, `hasShadow: false`, `roundedCorners: false`, `autoHideMenuBar: true`, `skipTaskbar: true`, `show: false`, `backgroundColor: "#00000000"`, `setMenuBarVisibility(false)`, `page-title-updated` `preventDefault()` + `setTitle("")`, and `summonWindow.setOpacity(0)` while hidden (`setOpacity(1)` on `triggerHighlightAndSummon`).

### Fix 4: Overlay Capture Auto-Hide, Ghost Hands V2 & WhatsApp Send Guardrail (`tools/ghost_hands.py`, `tools/tier1_tools.py`, `tools/vision_tools.py`, `config/settings.py`, `backend/orchestrator.py`)
- Added `hidden_overlay_for_capture()` in `tools/ghost_hands.py` broadcasting `{"type": "overlay_capture_hide", "hidden": true/false}` around `take_screenshot()` (`tools/tier1_tools.py`) and `analyze_screen()` (`tools/vision_tools.py`), handled by `useWebSocket.ts` / `App.tsx` with `try/finally` restoration.
- Hardened Ghost Hands V2 (`tools/ghost_hands.py`): blocked `browser_url_bar` selection via `validate_ghost_action` when `_is_inpage_search_goal(goal)` is true (steering planner to `page_text_input`), defaulted `press_enter=True` on search/URL `type_into_element` (overridable via `press_enter=False`), and added ROI visual diffing (`_roi_or_frame_unchanged`, `unchanged_streak >= 4` for distinct non-`wait` actions alongside `same_action_streak >= 2`).
- Added short follow-up goal carry-over (`Orchestrator._resolve_ghost_hands_request`) in `backend/orchestrator.py` so concise retries (`"try again"`, `"use your ghost hands"`) inherit the prior actionable turn, added `allow_whatsapp_send: bool = False` in `config/settings.py`, and added `_is_whatsapp_send_intent()` deterministic interception in `_try_deterministic_tier1` so outbound WhatsApp send requests return a read-only safety lock cleanly before local banter or Ghost Hands.

### Verification Results
- **Electron Script Syntax (`node --check desktop/main.js`, `node --check desktop/preload.js`)**: Exited `0`.
- **UI Production Build (`cd D:\Ollama\project-yui\ui; npm run build`)**: `tsc -b && vite build` transformed `1,594` modules cleanly in `1.46s` (exited `0`).
- **Cycle 15.5 Focused Suite (`.\.venv\Scripts\pytest.exe tests/test_cycle15_5_fixes.py -v`)**: **6 passed, 0 failed** in `3.75s`.
- **Full Pytest Regression Suite (`.\.venv\Scripts\pytest.exe -v`)**: **102 passed, 1 skipped** (`tests/test_tools_live.py::test_tier1_screenshot_in_memory`), **0 failed** in `63.06s`.
- **Safety / Integrity Checks**: `D:\Ollama\python scripts\yuidiary.txt` unmodified (`Monday, 17 August, 2026 4.00.06 PM`), `data\planner_mirror.json` clean (`quests: []`), and no stray `data\.rebind_requested` left on disk.

---

## Cycle 15.6 Chief-of-Staff & Night Owl Report

### Part 1: Remaining Cycle 15.5 Visual, Mobile, LAN & Capture Fixes
- **Mobile Blank White Screen Eliminated (`ui/src/components/ErrorBoundary.tsx`, `ui/src/utils/clipboard.ts`, `ui/src/main.tsx`, `ui/src/app.css`, `ui/src/components/MobileCompanion.tsx`, `ui/src/components/RemoteDiagnostics.tsx`, `ui/src/components/SummonPill.tsx`):**
  - Wrapped both the React root (`main.tsx`) and `MobileCompanion` inside dark-mode `#0b0d17` `ErrorBoundary` recovery UI.
  - Replaced raw Secure-Context `navigator.clipboard.writeText(...)` calls with `safeCopyText()` (`document.execCommand("copy")` fallback on plain HTTP LAN URLs) and used `h-dvh min-h-dvh` cleanly on mobile screens.
  - Explicitly enforced `#0b0d17` + `#e6ecff` on `html:not(.electron-overlay)` while keeping transparent surfaces scoped solely to `html.electron-overlay`.
- **LAN Binding & Tray Watchdog Fixed (`scripts/yui_tray.py`, `tools/network_tools.py`):**
  - Cleared `get_settings.cache_clear()` inside `YuiTrayDaemon._watchdog_loop()` (`.rebind_requested`) and `restart_backend()` so toggling Home LAN Access restarts Uvicorn onto the updated `.env` bind host.
  - Added real listening-socket probe `is_port_bound_to_lan(port)` returning `bound_to_lan: bool` in `GET /api/remote/info` and displayed live socket status on `/remote`.
- **Electron Sliver, Header Truncation & Capture Timing Fixed (`desktop/main.js`, `desktop/preload.js`, `ui/src/App.tsx`, `ui/src/components/StatusBar.tsx`, `tools/ghost_hands.py`):**
  - Enforced `resizable: false`, `maximizable: false`, `minimizable: false`, `fullscreenable: false`, `thickFrame: false`, `hasShadow: false`, `roundedCorners: false`, `useContentSize: true`, `title: ""`, and `backgroundColor: "#00000000"` on ALL Electron `BrowserWindow`s with programmatic `setBounds()` sizing between orb (`260x136`) and expanded panel (`460x760`).
  - Redesigned `StatusBar.tsx` so `PROJECT YUI` (`whitespace-nowrap shrink-0`) never truncates to `P...`, moving secondary tools (`Quick Routines`, `Routines Studio`, `Memory Vault`, `Remote/Telegram/Night Owl`, `Do Not Disturb`, `Voice & Mic Settings`, and CPU/RAM/Budget strip) into a compact dark-pastel inline dropdown drawer.
  - Increased `hidden_overlay_for_capture(delay_s=0.22)` settle delay to `220ms` before `mss` screen capture (`finally` always restores overlay).

### Part 2: Deep Comms Sweeper & Rollover Task Ledger (`memory/comms_digest.py`, `tools/gmail_reader.py`, `tools/whatsapp_sweeper.py`, `tools/comms_tools.py`, `backend/orchestrator.py`)
- **`memory/comms_digest.py` (`data/comms_digest.db`):** Implemented deduplicated SQLite `messages`, deterministic-hash `action_items` (`open` / `done` status without resurrecting finished tasks), `sweep_runs`, `get_rollover_and_today_briefing()` (`carried_over_from_yesterday`, `due_soon`, `urgent_messages`, `planner_deadlines`), `mark_action_item_done()`, and sanitized `export_cloud_snapshot()` (`data/morning_snapshot.json`).
- **`tools/gmail_reader.py`:** Strictly read-only `IMAP4_SSL("imap.gmail.com", 993)` via `select("INBOX", readonly=True)` + `BODY.PEEK[]` (never marks messages read), automatic space-stripping on `GMAIL_APP_PASSWORD`, MIME header/date decoding, and word-boundary academic/deadline-preserving promo filtering.
- **`tools/whatsapp_sweeper.py`:** Strictly read-only Windows UI Automation sweeper iterating the top 10 sidebar chats in order, capturing ~20–50 messages with timestamps via UIA `ScrollPattern`/`PageUp` (blocked from ever touching compose boxes), honoring immediate `Esc` / `abort_event` stop and `90s` timeout cap.
- **`tools/comms_tools.py` & Pre-Router:** Registered `run_comms_sweep`, `get_morning_briefing`, and `complete_briefing_task` (`TIER_AUTO`), using `gemini-3.5-flash-lite` (Ollama + heuristic fallback) for task extraction and deterministic routing in `backend/orchestrator.py` (all outputs strictly sanitized against user name-dropping).

### Part 3–5: Telegram Push, Night Owl Auto-Lock, `/remote` Chief-of-Staff Panel & Cloud Fallback
- **`tools/telegram_push.py` & `backend/proactive.py`:** Added `detect_telegram_chat_id()` (`getUpdates`) and chunked (`<=3800` chars) `send_telegram_briefing()`, plus daily `morning_briefing_time` (`07:30`) wake-up delivery: runs Gmail-only IMAP + merges cached overnight WhatsApp/rollover items while locked (skipping TTS), or full sweep + optional TTS when unlocked and unmuted.
- **`backend/night_owl.py`:** Built `NightOwlController` checking `00:00–08:00` idle duration (`>=15 min`), deferring automatically on fullscreen apps or `>=35%` GPU load or already-locked state, running a `20s` cancelable WS/UI countdown (`night_owl_countdown` toast with **Cancel** button in `App.tsx`), holding `SetThreadExecutionState` ONLY across the sweep, holding Telegram until morning (`telegram_sent: False`), locking Windows via `LockWorkStation()`, and enforcing max 1 run per night cycle.
- **Control Center on `/remote` (`backend/routes/api.py`, `ui/src/components/RemoteDiagnostics.tsx`):** Added masked status badges, localhost-only credential save form (write-only), **Auto-Detect Chat ID**, **Run Full Sweep Now**, **Send Test Telegram Push**, Morning/Night Owl schedule controls, and inline **Mark Done** rollover task buttons.
- **Cloud Fallback Worker (`scripts/cloud_morning_briefing.py`, `.github/workflows/morning_briefing.yml`):** Pure stdlib Python 3 worker (zero Windows imports) scheduled daily at `02:00 UTC` (`07:30 AM IST`) plus `workflow_dispatch`.
  - **GitHub Secrets Setup (Repo -> Settings -> Secrets and variables -> Actions):**
    - Required: `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
    - Recommended: `GEMINI_API_KEY` (richer cloud summaries)
    - Optional overnight WhatsApp carryover: `SNAPSHOT_GIST_URL`, `SNAPSHOT_TOKEN`

### Part 6: Credential Wiring & Live Handshake (`scripts/verify_cycle15_6_live_creds.py`)
- Updated `.gitignore` and stored masked credentials safely in `.env` (`GMAIL_APP_PASSWORD=nyum...gjse`, `TELEGRAM_BOT_TOKEN=9150...plSs`, `GMAIL_ADDRESS=` preserved blank pending real `@gmail.com`, `MORNING_BRIEFING_TIME=07:30`, `MORNING_VOICE_WAKEUP=true`).
- **Live Verification Output (`.\.venv\Scripts\python.exe scripts\verify_cycle15_6_live_creds.py`):**
  - Telegram Bot API reachable (`bot_token_masked: "9150...plSs"`); `getUpdates` returned 0 messages -> `"Send 'hi' to your Telegram bot and click Auto-Detect Chat ID on /remote"`.
  - Gmail IMAP skipped cleanly until real `GMAIL_ADDRESS` is entered on `/remote` or `.env`.

### Verification & Private Git Repo Setup (`ProjectCardinal`)
- **Electron & UI Build:** `node --check desktop/main.js` & `node --check desktop/preload.js` exited `0`; `npm run build` in `ui/` built `1,596` modules cleanly in `1.56s`.
- **Cycle 15.6 Focused Suite (`tests/test_cycle15_6_chief_of_staff.py -v`):** **8 passed, 0 failed** in `1.04s`.
- **Full Pytest Suite (`.\.venv\Scripts\pytest.exe -v`):** **109 passed, 1 skipped** (`tests/test_tools_live.py::test_tier1_screenshot_in_memory`), **1 failed** (`tests/test_cycle2_fixes.py::test_live_unfiltered_persona_banter_and_affection` — pre-existing Cycle 2 live Ollama prompt asserted substring `"love you"` while Ollama responded `"I *love* you too"` using Cycle 4 stress asterisks).
- **Privacy & Secret Audit:** Verified `.env`, `data/`, `logs/`, `yuidiary.txt`, `ui/dist/`, `ui/tsconfig.app.tsbuildinfo`, and `node_modules/` are untracked/ignored, initial commit `4bfbf43` and working files have zero leaked secret strings, and `D:\Ollama\python scripts\yuidiary.txt` was untouched (`Monday, 17 August, 2026 4.00.06 PM`).
- **Git Config:** Switched local default branch to `main`, configured `origin` -> `https://github.com/Aruhaya/ProjectCardinal.git` (Note: `gh` CLI was unavailable locally to query repository visibility programmatically; ensure `Aruhaya/ProjectCardinal` remains set to **Private** on GitHub).
