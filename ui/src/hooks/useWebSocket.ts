import { useCallback, useEffect, useRef, useState } from "react";
import type {
  AssistantState,
  Budget,
  ChatMessage,
  GhostHandsStatus,
  SystemStats,
  ToolConfirmation,
} from "../types";
import { safeUuid } from "../utils/safeUuid";

const WS_URL = "ws://localhost:8321/ws";
const API_BASE = "http://localhost:8321";

export function useWebSocket() {
  const [connectionStatus, setConnectionStatus] = useState<
    "connecting" | "connected" | "disconnected"
  >("connecting");
  const [assistantState, setAssistantState] = useState<AssistantState>("idle");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [systemStats, setSystemStats] = useState<SystemStats | null>(null);
  const [budget, setBudget] = useState<Budget | null>(null);
  const [routingMode, setRoutingMode] = useState<string>("Local Banter");
  const [lastError, setLastError] = useState<string | null>(null);
  const [audioLevel, setAudioLevel] = useState<number>(0);
  const [ttsMuted, setTtsMuted] = useState<boolean>(false);
  const [focusGuardActive, setFocusGuardActive] = useState<boolean>(false);
  const [focusGuardPaused, setFocusGuardPaused] = useState<boolean>(false);
  const [liveActive, setLiveActive] = useState<boolean>(false);
  const [liveScreenShare, setLiveScreenShare] = useState<boolean>(true);
  const [dndEnabled, setDndEnabled] = useState<boolean>(false);
  const [ghostHandsStatus, setGhostHandsStatus] = useState<GhostHandsStatus | null>(null);
  const [overlayCaptureHide, setOverlayCaptureHide] = useState<boolean>(false);
  const [nightOwlCountdown, setNightOwlCountdown] = useState<{
    active: boolean;
    seconds_remaining: number;
    message: string;
  } | null>(null);
  const sessionIdRef = useRef<string>("default");

  const wsRef = useRef<WebSocket | null>(null);
  const reconnectAttemptRef = useRef(0);
  const reconnectTimerRef = useRef<number | null>(null);

  const fetchStatus = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/status`);
      if (!res.ok) return;
      const data = await res.json();
      if (data.budget) {
        const spent = Number(data.budget.spent ?? 0);
        const limit = Number(data.budget.limit ?? 2000);
        setBudget({
          spent,
          limit,
          percent: Number(
            data.budget.percent ?? (limit > 0 ? (spent / limit) * 100 : 0)
          ),
          currency: "INR",
        });
      }
      if (data.routing_mode) {
        setRoutingMode(String(data.routing_mode));
      }
      if (data.focus_guard) {
        setFocusGuardActive(Boolean(data.focus_guard.active));
        setFocusGuardPaused(Boolean(data.focus_guard.paused));
      }
      if (data.live_copilot) {
        const isLive = Boolean(data.live_copilot.active);
        setLiveActive(isLive);
        if (typeof data.live_copilot.share_screen === "boolean") {
          setLiveScreenShare(data.live_copilot.share_screen);
        }
        if (isLive) {
          setAssistantState("live");
        }
      }
      if (typeof data.dnd_enabled === "boolean") {
        setDndEnabled(Boolean(data.dnd_enabled));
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
            if (nextState === "idle") {
              setAudioLevel(0);
            }
            break;
          }

          case "audio_level": {
            setAudioLevel(Number(msg.level ?? 0));
            break;
          }

          case "user_transcript": {
            const spoken = String(msg.text ?? "").trim();
            if (spoken) {
              setMessages((prev) => [
                ...prev,
                {
                  id: safeUuid(),
                  role: "user",
                  content: spoken,
                  source: "local",
                  timestamp: new Date().toLocaleTimeString([], {
                    hour: "2-digit",
                    minute: "2-digit",
                  }),
                },
              ]);
            }
            break;
          }

          case "assistant_text": {
            const text = String(msg.text ?? msg.payload?.content ?? "");
            const rawSource = String(msg.source ?? "ollama").toLowerCase();
            const source: "local" | "cloud" | "live" =
              rawSource === "live"
                ? "live"
                : rawSource.includes("gemini") || rawSource === "cloud"
                ? "cloud"
                : "local";
            setRoutingMode(
              source === "live"
                ? "⚡ Live"
                : source === "cloud"
                ? "Cloud / Tool"
                : "Local Banter"
            );
            setMessages((prev) => [
              ...prev,
              {
                id: safeUuid(),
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

          case "focus_guard_status": {
            setFocusGuardActive(Boolean(msg.active));
            setFocusGuardPaused(Boolean(msg.paused));
            break;
          }

          case "focus_guard_alert": {
            const alertText = String(msg.message ?? "Get back to work!");
            setMessages((prev) => [
              ...prev,
              {
                id: safeUuid(),
                role: "assistant",
                content: `🛡️ Focus Guard: ${alertText}`,
                source: "focus",
                timestamp: new Date().toLocaleTimeString([], {
                  hour: "2-digit",
                  minute: "2-digit",
                }),
              },
            ]);
            break;
          }

          case "live_status": {
            const isActive = Boolean(msg.active);
            setLiveActive(isActive);
            if (typeof msg.share_screen === "boolean") {
              setLiveScreenShare(msg.share_screen);
            }
            if (isActive) {
              setAssistantState("live");
              setRoutingMode("⚡ Live");
            }
            break;
          }

          case "live_state": {
            // Keep radiant 'live' orb active across multi-turn listening/speaking transitions
            setLiveActive(true);
            setAssistantState("live");
            if (String(msg.state ?? "").toLowerCase() === "listening") {
              setAudioLevel(0);
            }
            break;
          }

          case "ghost_hands_status": {
            setGhostHandsStatus({
              active: Boolean(msg.active),
              hide_overlay: Boolean(msg.hide_overlay),
              aborted: Boolean(msg.aborted),
              step: Number(msg.step ?? 0),
              max_steps: Number(msg.max_steps ?? 20),
              last_action: msg.last_action ? String(msg.last_action) : "",
              goal: msg.goal ? String(msg.goal) : "",
            });
            break;
          }

          case "overlay_capture_hide": {
            setOverlayCaptureHide(Boolean(msg.hidden));
            break;
          }

          case "night_owl_countdown": {
            if (msg.active) {
              setNightOwlCountdown({
                active: true,
                seconds_remaining: Number(msg.seconds_remaining ?? 20),
                message: String(msg.message ?? "Night Owl sweep & lock countdown active"),
              });
            } else {
              setNightOwlCountdown(null);
            }
            break;
          }

          case "tool_executed": {
            const label = String(msg.label ?? `Executed: ${msg.tool_name ?? "tool"}`);
            const toolName = String(msg.tool_name ?? "tool");
            const success = msg.success !== false;
            setMessages((prev) => [
              ...prev,
              {
                id: `exec-${safeUuid()}`,
                role: "assistant",
                content: "",
                source: "local",
                timestamp: new Date().toLocaleTimeString([], {
                  hour: "2-digit",
                  minute: "2-digit",
                }),
                toolExecution: { toolName, label, success },
              },
            ]);
            break;
          }

          case "new_chat_started": {
            const nextSid = String(msg.session_id ?? "default");
            const greeting = String(msg.greeting ?? "").trim();
            sessionIdRef.current = nextSid;
            setMessages(
              greeting
                ? [
                    {
                      id: safeUuid(),
                      role: "assistant",
                      content: greeting,
                      source: "local",
                      timestamp: new Date().toLocaleTimeString([], {
                        hour: "2-digit",
                        minute: "2-digit",
                      }),
                    },
                  ]
                : []
            );
            setAssistantState("idle");
            break;
          }

          case "proactive_config": {
            if (typeof msg.dnd_enabled === "boolean") {
              setDndEnabled(Boolean(msg.dnd_enabled));
            }
            break;
          }

          case "briefing_card": {
            const br = msg.briefing;
            if (br) {
              setMessages((prev) => [
                ...prev,
                {
                  id: `briefing-${safeUuid()}`,
                  role: "assistant",
                  content: String(br.summary_text ?? ""),
                  source: "proactive",
                  timestamp: new Date().toLocaleTimeString([], {
                    hour: "2-digit",
                    minute: "2-digit",
                  }),
                  briefing: br,
                },
              ]);
            }
            break;
          }

          case "tool_request":
          case "tool_confirmation": {
            const id = String(msg.request_id ?? msg.payload?.id ?? safeUuid());
            const name = String(msg.tool_name ?? msg.payload?.name ?? "unknown");
            const description = String(
              msg.description ?? msg.payload?.description ?? ""
            );
            const args = (msg.arguments ?? msg.payload?.arguments ?? {}) as Record<
              string,
              unknown
            >;
            const toolCard: ToolConfirmation = {
              id,
              name,
              description,
              arguments: args,
              status: "pending",
            };
            // Mark any older unactioned pending cards as expired & insert inline chronologically
            setMessages((prev) => [
              ...prev.map((m) =>
                m.toolConfirmation && m.toolConfirmation.status === "pending"
                  ? { ...m, toolConfirmation: { ...m.toolConfirmation, status: "expired" as const } }
                  : m
              ),
              {
                id: `tool-${id}`,
                role: "assistant",
                content: "",
                source: "local",
                timestamp: new Date().toLocaleTimeString([], {
                  hour: "2-digit",
                  minute: "2-digit",
                }),
                toolConfirmation: toolCard,
              },
            ]);
            window.setTimeout(() => {
              setMessages((prev) =>
                prev.map((m) =>
                  m.toolConfirmation?.id === id && m.toolConfirmation.status === "pending"
                    ? { ...m, toolConfirmation: { ...m.toolConfirmation, status: "expired" } }
                    : m
                )
              );
            }, 60000);
            fetchStatus();
            break;
          }

          case "tool_result": {
            const reqId = String(msg.request_id ?? "");
            setMessages((prev) =>
              prev.map((m) =>
                m.toolConfirmation?.id === reqId
                  ? {
                      ...m,
                      toolConfirmation: {
                        ...m.toolConfirmation,
                        status: msg.success ? "confirmed" : "denied",
                      },
                    }
                  : m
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

          case "reminder_alert": {
            const title = String(msg.reminder?.title ?? "Reminder due");
            setMessages((prev) => [
              ...prev,
              {
                id: safeUuid(),
                role: "assistant",
                content: `⏰ **Reminder:** ${title}`,
                source: "local",
                timestamp: new Date().toLocaleTimeString([], {
                  hour: "2-digit",
                  minute: "2-digit",
                }),
              },
            ]);
            break;
          }

          case "error": {
            const errMsg = String(msg.message ?? msg.payload?.message ?? "Unknown error");
            setLastError(errMsg);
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
          id: safeUuid(),
          role: "user",
          content: trimmed,
          source: "local",
          timestamp: new Date().toLocaleTimeString([], {
            hour: "2-digit",
            minute: "2-digit",
          }),
        },
      ]);
      sendMessage("user_text", { text: trimmed, session_id: sessionIdRef.current, input_mode: "text" });
    },
    [sendMessage]
  );

  const respondToTool = useCallback(
    (requestId: string, approved: boolean) => {
      setMessages((prev) =>
        prev.map((m) =>
          m.toolConfirmation?.id === requestId
            ? {
                ...m,
                toolConfirmation: {
                  ...m.toolConfirmation,
                  status: approved ? "confirmed" : "denied",
                },
              }
            : m
        )
      );
      sendMessage("tool_confirm", { request_id: requestId, approved });
    },
    [sendMessage]
  );

  const clearError = useCallback(() => setLastError(null), []);

  const toggleTtsMute = useCallback(() => {
    setTtsMuted((prev) => {
      const next = !prev;
      sendMessage("set_tts_muted", { muted: next });
      return next;
    });
  }, [sendMessage]);

  const toggleLive = useCallback(() => {
    if (liveActive) {
      sendMessage("live_stop");
    } else {
      sendMessage("live_start", { share_screen: liveScreenShare });
    }
  }, [liveActive, liveScreenShare, sendMessage]);

  const toggleLiveScreen = useCallback(() => {
    const next = !liveScreenShare;
    setLiveScreenShare(next);
    sendMessage("live_toggle_screen", { enabled: next });
  }, [liveScreenShare, sendMessage]);

  const toggleFocusGuard = useCallback(() => {
    const action = focusGuardActive ? "pause" : focusGuardPaused ? "stop" : "start";
    sendMessage("focus_guard_control", { action });
  }, [focusGuardActive, focusGuardPaused, sendMessage]);

  const stopGhostHands = useCallback(() => {
    sendMessage("ghost_hands_stop");
  }, [sendMessage]);

  const startNewChat = useCallback(() => {
    sendMessage("new_chat");
  }, [sendMessage]);

  const toggleDnd = useCallback(() => {
    setDndEnabled((prev) => {
      const next = !prev;
      sendMessage("toggle_dnd", { enabled: next });
      return next;
    });
  }, [sendMessage]);

  const requestBriefing = useCallback(() => {
    sendMessage("request_briefing");
  }, [sendMessage]);

  const cancelNightOwl = useCallback(() => {
    setNightOwlCountdown(null);
    sendMessage("night_owl_cancel");
  }, [sendMessage]);

  return {
    connectionStatus,
    assistantState,
    messages,
    systemStats,
    budget,
    routingMode,
    lastError,
    audioLevel,
    ttsMuted,
    focusGuardActive,
    focusGuardPaused,
    liveActive,
    liveScreenShare,
    dndEnabled,
    ghostHandsStatus,
    overlayCaptureHide,
    nightOwlCountdown,
    clearError,
    toggleTtsMute,
    toggleLive,
    toggleLiveScreen,
    toggleFocusGuard,
    toggleDnd,
    requestBriefing,
    cancelNightOwl,
    stopGhostHands,
    startNewChat,
    sendMessage,
    sendUserText,
    respondToTool,
  };
}
