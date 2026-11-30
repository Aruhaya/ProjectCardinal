/* ── Assistant state type ─────────────────────────────── */
export type AssistantState = "idle" | "listening" | "thinking" | "speaking";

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

/* ── Chat message model ──────────────────────────────── */
export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  source: "local" | "cloud";
  timestamp: string;
  isStreaming?: boolean;
}

/* ── Tool confirmation model ─────────────────────────── */
export interface ToolConfirmation {
  id: string;
  name: string;
  description: string;
  arguments: Record<string, unknown>;
  status: "pending" | "confirmed" | "denied";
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
