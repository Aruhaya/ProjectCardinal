"""
App-wide constants that never change at runtime.
"""

APP_NAME = "Project Yui"
APP_VERSION = "0.1.0"
APP_CODENAME = "Jarvis"

# ── Tool Tiers ──────────────────────────────────────
TIER_AUTO = 1       # Read-only, no confirmation needed
TIER_CONFIRM = 2    # Mutating actions, requires explicit user confirmation

# ── Memory Retrieval Windows ────────────────────────
WORKING_CONTEXT_TURNS = 10          # Last N conversation turns
EPISODIC_WINDOW_DAYS = 7            # Recent episodic memory
SEMANTIC_TOP_K = 5                  # Top-K semantic recall results

# ── Budget Thresholds ───────────────────────────────
BUDGET_HARD_BLOCK_PERCENT = 100.0
BUDGET_DOWNGRADE_PERCENT = 80.0

# ── Audio ───────────────────────────────────────────
SAMPLE_RATE = 16000
CHANNELS = 1
VAD_FRAME_MS = 30                   # WebRTC VAD frame duration
SILENCE_THRESHOLD_MS = 800          # Silence before finalizing utterance
WAKE_WORD_THRESHOLD = 0.5           # Confidence threshold for wake word

# ── WebSocket Message Types ─────────────────────────
WS_MSG_USER_TEXT = "user_text"
WS_MSG_ASSISTANT_TEXT = "assistant_text"
WS_MSG_AUDIO_CHUNK = "audio_chunk"
WS_MSG_STATE_CHANGE = "state_change"
WS_MSG_TOOL_REQUEST = "tool_request"
WS_MSG_TOOL_CONFIRM = "tool_confirm"
WS_MSG_TOOL_RESULT = "tool_result"
WS_MSG_ERROR = "error"

# ── Assistant States ────────────────────────────────
STATE_IDLE = "idle"
STATE_LISTENING = "listening"
STATE_THINKING = "thinking"
STATE_SPEAKING = "speaking"
