/* ── Assistant state type ─────────────────────────────── */
export type AssistantState = "idle" | "listening" | "thinking" | "speaking" | "live";

/* ── WebSocket message types ─────────────────────────── */
export interface WSMessage {
  type: string;
  payload: Record<string, unknown>;
  timestamp?: string;
}

export interface WSStateUpdate {
  type: "state_update";
  payload: {
    state: AssistantState;
  };
}

export interface WSChatMessage {
  type: "chat_message";
  payload: {
    role: "user" | "assistant";
    content: string;
    source: "local" | "cloud";
    timestamp: string;
  };
}

export interface WSPartialResponse {
  type: "partial_response";
  payload: {
    delta: string;
  };
}

export interface WSToolConfirmation {
  type: "tool_confirmation";
  payload: {
    id: string;
    name: string;
    description: string;
    arguments: Record<string, unknown>;
  };
}

export interface WSSystemStats {
  type: "system_stats";
  payload: {
    cpu_percent: number;
    ram_percent: number;
    ram_used_gb: number;
    ram_total_gb: number;
    battery_percent: number | null;
    battery_charging: boolean;
  };
}

export interface WSBudgetUpdate {
  type: "budget_update";
  payload: {
    spent: number;
    limit: number;
    currency: string;
  };
}

export interface WSError {
  type: "error";
  payload: {
    message: string;
    code?: string;
  };
}

export interface DeskBriefingDeadline {
  title: string;
  subject?: string;
  due?: string;
  category?: string;
}

export interface DeskBriefingReminder {
  id?: number;
  title: string;
  trigger_at?: string;
}

export interface DeskBriefing {
  generated_at: string;
  headlines: string[];
  deadlines: DeskBriefingDeadline[];
  reminders: DeskBriefingReminder[];
  last_thread?: {
    session_id?: string;
    open_threads?: string;
    topics?: string;
    summary?: string;
  } | null;
  alerts: string[];
  summary_text: string;
}

/* ── Chat message model ──────────────────────────────── */
export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  source: "local" | "cloud" | "live" | "focus" | "proactive";
  timestamp: string;
  isStreaming?: boolean;
  briefing?: DeskBriefing;
  toolConfirmation?: ToolConfirmation;
  toolExecution?: {
    toolName: string;
    label: string;
    success: boolean;
  };
}

/* ── Tool confirmation model ─────────────────────────── */
export interface ToolConfirmation {
  id: string;
  name: string;
  description: string;
  arguments: Record<string, unknown>;
  status: "pending" | "confirmed" | "denied" | "expired";
}

/* ── System stats model ──────────────────────────────── */
export interface SystemStats {
  cpu_percent: number;
  ram_percent: number;
  ram_used_gb: number;
  ram_total_gb: number;
  battery_percent: number | null;
  battery_charging: boolean;
}

/* ── Budget model ────────────────────────────────────── */
export interface Budget {
  spent: number;
  limit: number;
  percent?: number;
  currency: string;
}

/* ── App state ───────────────────────────────────────── */
export interface AppState {
  connectionStatus: "connecting" | "connected" | "disconnected";
  assistantState: AssistantState;
  messages: ChatMessage[];
  pendingTools: ToolConfirmation[];
  systemStats: SystemStats | null;
  budget: Budget | null;
  streamingContent: string;
}

/* ── Send message types ──────────────────────────────── */
export type OutgoingMessageType =
  | "chat_message"
  | "tool_response"
  | "start_listening"
  | "stop_listening"
  | "cancel";

export interface GhostHandsStatus {
  active: boolean;
  hide_overlay?: boolean;
  aborted?: boolean;
  step: number;
  max_steps: number;
  last_action?: string;
  goal?: string;
}

export interface SummonOpenPayload {
  text: string;
  source_hwnd: number;
  source_title: string;
}

export interface YuiOverlayBridge {
  isElectron: boolean;
  setIgnoreMouseEvents: (ignore: boolean) => void;
  setExpandedBounds?: (expanded: boolean) => void;
  setGhostOverlayHidden?: (hidden: boolean) => void;
  onToggleExpand: (callback: () => void) => () => void;
  onToggleLive?: (callback: () => void) => () => void;
  onSummonOpen?: (callback: (payload: SummonOpenPayload) => void) => () => void;
  hideSummonWindow?: () => void;
  replaceInSourceWindow?: (payload: {
    source_hwnd: number;
    replacement_text: string;
  }) => Promise<unknown>;
}

declare global {
  interface Window {
    yuiOverlay?: YuiOverlayBridge;
  }
}
