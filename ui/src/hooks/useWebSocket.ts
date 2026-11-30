import { useCallback, useEffect, useRef, useState } from "react";
import type {
  AssistantState,
  Budget,
  ChatMessage,
  SystemStats,
  ToolConfirmation,
} from "../types";

const WS_URL = "ws://localhost:8321/ws";
const API_BASE = "http://localhost:8321";

export function useWebSocket() {
  const [connectionStatus, setConnectionStatus] = useState<
    "connecting" | "connected" | "disconnected"
  >("connecting");
  const [assistantState, setAssistantState] = useState<AssistantState>("idle");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [pendingTools, setPendingTools] = useState<ToolConfirmation[]>([]);
  const [systemStats, setSystemStats] = useState<SystemStats | null>(null);
  const [budget, setBudget] = useState<Budget | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const reconnectAttemptRef = useRef(0);
  const reconnectTimerRef = useRef<number | null>(null);

  const fetchStatus = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/status`);
      if (!res.ok) return;
      const data = await res.json();
      if (data.budget) {
        setBudget({
          spent: Number(data.budget.spent ?? 0),
          limit: Number(data.budget.limit ?? 2000),
          currency: "INR",
        });
      }
      if (data.system) {
        setSystemStats({
          cpu_percent: Number(data.system.cpu_percent ?? 0),
          ram_percent: Number(data.system.ram_percent ?? 0),
          ram_used_gb: Number(data.system.ram_used_gb ?? 0),
          ram_total_gb: Number(data.system.ram_total_gb ?? 0),
          battery_percent:
            data.system.battery_percent !== undefined
              ? data.system.battery_percent
              : null,
          battery_charging: Boolean(data.system.battery_charging ?? false),
        });
      }
    } catch {
      // Backend might not be up yet
    }
  }, []);

  const connect = useCallback(() => {
    if (
      wsRef.current &&
      (wsRef.current.readyState === WebSocket.OPEN ||
        wsRef.current.readyState === WebSocket.CONNECTING)
    ) {
      return;
    }

    setConnectionStatus("connecting");
    const ws = new WebSocket(WS_URL);
    wsRef.current = ws;

    ws.onopen = () => {
      setConnectionStatus("connected");
      reconnectAttemptRef.current = 0;
      fetchStatus();
    };

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        const type = msg.type as string;

        switch (type) {
          case "state_change":
          case "state_update": {
            const nextState = (msg.state ?? msg.payload?.state ?? "idle") as AssistantState;
            setAssistantState(nextState);
            break;
          }

          case "assistant_text": {
            const text = String(msg.text ?? msg.payload?.content ?? "");
            const rawSource = String(msg.source ?? "ollama").toLowerCase();
            const source: "local" | "cloud" =
              rawSource.includes("gemini") || rawSource === "cloud"
                ? "cloud"
                : "local";
            setMessages((prev) => [
              ...prev,
              {
                id: crypto.randomUUID(),
                role: "assistant",
                content: text,
                source,
                timestamp: new Date().toLocaleTimeString([], {
                  hour: "2-digit",
                  minute: "2-digit",
                }),
              },
            ]);
            fetchStatus();
            break;
          }

          case "tool_request":
          case "tool_confirmation": {
            const id = String(msg.request_id ?? msg.payload?.id ?? crypto.randomUUID());
            const name = String(msg.tool_name ?? msg.payload?.name ?? "unknown");
            const description = String(
              msg.description ?? msg.payload?.description ?? ""
            );
            const args = (msg.arguments ?? msg.payload?.arguments ?? {}) as Record<
              string,
              unknown
            >;
            setPendingTools((prev) => [
              ...prev,
              { id, name, description, arguments: args, status: "pending" },
            ]);
            break;
          }

          case "tool_result": {
            const reqId = String(msg.request_id ?? "");
            setPendingTools((prev) =>
              prev.map((t) =>
                t.id === reqId
                  ? { ...t, status: msg.success ? "confirmed" : "denied" }
                  : t
              )
            );
            break;
          }

          case "system_stats": {
            const p = msg.payload ?? msg;
            setSystemStats({
              cpu_percent: Number(p.cpu_percent ?? 0),
              ram_percent: Number(p.ram_percent ?? 0),
              ram_used_gb: Number(p.ram_used_gb ?? 0),
              ram_total_gb: Number(p.ram_total_gb ?? 0),
              battery_percent:
                p.battery_percent !== undefined ? p.battery_percent : null,
              battery_charging: Boolean(p.battery_charging ?? false),
            });
            break;
          }

          case "budget_update": {
            const p = msg.payload ?? msg;
            setBudget({
              spent: Number(p.spent ?? 0),
              limit: Number(p.limit ?? 2000),
              currency: String(p.currency ?? "INR"),
            });
            break;
          }

          case "error": {
            const errMsg = String(msg.message ?? msg.payload?.message ?? "Unknown error");
            setMessages((prev) => [
              ...prev,
              {
                id: crypto.randomUUID(),
                role: "assistant",
                content: `⚠ ${errMsg}`,
                source: "local",
                timestamp: new Date().toLocaleTimeString([], {
                  hour: "2-digit",
                  minute: "2-digit",
                }),
              },
            ]);
            break;
          }
        }
      } catch {
        // Ignore malformed messages
      }
    };

    ws.onclose = () => {
      setConnectionStatus("disconnected");
      wsRef.current = null;
      const attempt = reconnectAttemptRef.current;
      const delay = Math.min(1000 * Math.pow(2, attempt), 15000);
      reconnectAttemptRef.current = attempt + 1;
      reconnectTimerRef.current = window.setTimeout(connect, delay);
    };

    ws.onerror = () => {
      ws.close();
    };
  }, [fetchStatus]);

  useEffect(() => {
    connect();
    const interval = window.setInterval(fetchStatus, 10000);
    return () => {
      window.clearInterval(interval);
      if (reconnectTimerRef.current) {
        window.clearTimeout(reconnectTimerRef.current);
      }
      wsRef.current?.close();
    };
  }, [connect, fetchStatus]);

  const sendMessage = useCallback(
    (type: string, payload: Record<string, unknown> = {}) => {
      if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type, ...payload }));
        return true;
      }
      return false;
    },
    []
  );

  const sendUserText = useCallback(
    (text: string) => {
      const trimmed = text.trim();
      if (!trimmed) return;
      setMessages((prev) => [
        ...prev,
        {
          id: crypto.randomUUID(),
          role: "user",
          content: trimmed,
          source: "local",
          timestamp: new Date().toLocaleTimeString([], {
            hour: "2-digit",
            minute: "2-digit",
          }),
        },
      ]);
      sendMessage("user_text", { text: trimmed, session_id: "default" });
    },
    [sendMessage]
  );

  const respondToTool = useCallback(
    (requestId: string, approved: boolean) => {
      setPendingTools((prev) =>
        prev.map((t) =>
          t.id === requestId
            ? { ...t, status: approved ? "confirmed" : "denied" }
            : t
        )
      );
      sendMessage("tool_confirm", { request_id: requestId, approved });
    },
    [sendMessage]
  );

  return {
    connectionStatus,
    assistantState,
    messages,
    pendingTools,
    systemStats,
    budget,
    sendMessage,
    sendUserText,
    respondToTool,
  };
}
