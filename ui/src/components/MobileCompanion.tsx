import { useCallback, useEffect, useRef, useState } from "react";
import {
  BellOff,
  Cpu,
  KeyRound,
  Lock,
  MessageSquarePlus,
  Mic,
  MicOff,
  Moon,
  Play,
  Send,
  Sparkles,
  Volume2,
  VolumeX,
  Workflow,
  X,
} from "lucide-react";
import type { ChatMessage, DeskBriefing, SystemStats } from "../types";
import { safeUuid } from "../utils/safeUuid";
import { ErrorBoundary } from "./ErrorBoundary";

interface RoutineItem {
  id: string;
  title: string;
  description?: string;
}

function getApiBase(): string {
  if (typeof window !== "undefined") {
    return window.location.origin;
  }
  return "http://localhost:8321";
}

function getWsUrl(token: string): string {
  if (typeof window === "undefined") {
    return token ? `ws://localhost:8321/ws?token=${encodeURIComponent(token)}` : "ws://localhost:8321/ws";
  }
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const base = `${proto}//${window.location.host}/ws`;
  return token ? `${base}?token=${encodeURIComponent(token)}` : base;
}

export function MobileCompanion() {
  return (
    <ErrorBoundary title="Mobile Companion Error">
      <MobileCompanionInner />
    </ErrorBoundary>
  );
}

function MobileCompanionInner() {
  const apiBase = getApiBase();
  const [token, setToken] = useState<string>(() => {
    if (typeof window === "undefined") return "";
    // Capture #token=... immediately before initial render
    const hash = window.location.hash || "";
    const m = hash.match(/token=([^&]+)/);
    if (m && m[1]) {
      const parsed = decodeURIComponent(m[1]);
      localStorage.setItem("yui_mobile_token", parsed);
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
      return parsed;
    }
    return localStorage.getItem("yui_mobile_token") || "";
  });
  const [tokenDraft, setTokenDraft] = useState<string>("");
  const [authNeeded, setAuthNeeded] = useState<boolean>(false);

  const [connState, setConnState] = useState<"connecting" | "connected" | "disconnected">("connecting");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState<string>("");
  const [stats, setStats] = useState<SystemStats | null>(null);
  const [dndEnabled, setDndEnabled] = useState<boolean>(false);
  const [volume, setVolume] = useState<number>(50);
  const [routines, setRoutines] = useState<RoutineItem[]>([]);
  const [showRoutines, setShowRoutines] = useState<boolean>(false);
  const [briefing, setBriefing] = useState<DeskBriefing | null>(null);
  const [listening, setListening] = useState<boolean>(false);
  const [banner, setBanner] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const speechSupported =
    typeof window !== "undefined" &&
    Boolean(
      (window as unknown as Record<string, unknown>).SpeechRecognition ||
        (window as unknown as Record<string, unknown>).webkitSpeechRecognition
    );

  const authedFetch = useCallback(
    async (path: string, init: RequestInit = {}) => {
      const headers = new Headers(init.headers || {});
      if (token) {
        headers.set("Authorization", `Bearer ${token}`);
      }
      const res = await fetch(`${apiBase}${path}`, { ...init, headers });
      if (res.status === 401) {
        setAuthNeeded(true);
        throw new Error("Token required");
      }
      return res;
    },
    [apiBase, token]
  );

  const loadRemoteState = useCallback(async () => {
    try {
      const [sRes, rRes] = await Promise.all([
        authedFetch("/api/status"),
        authedFetch("/api/routines"),
      ]);
      if (sRes.ok) {
        const s = await sRes.json();
        setAuthNeeded(false);
        if (typeof s.dnd_enabled === "boolean") setDndEnabled(s.dnd_enabled);
        if (s.system) {
          setStats({
            cpu_percent: Number(s.system.cpu_percent ?? 0),
            ram_percent: Number(s.system.ram_percent ?? 0),
            ram_used_gb: Number(s.system.ram_used_gb ?? 0),
            ram_total_gb: Number(s.system.ram_total_gb ?? 0),
            battery_percent: s.system.battery_percent ?? null,
            battery_charging: Boolean(s.system.battery_charging ?? false),
          });
        }
      }
      if (rRes.ok) {
        const r = await rRes.json();
        setRoutines(Array.isArray(r.routines) ? r.routines : []);
      }
    } catch {
      // Handled cleanly via authNeeded state
    }
  }, [authedFetch]);

  useEffect(() => {
    loadRemoteState();
  }, [loadRemoteState]);

  useEffect(() => {
    const ws = new WebSocket(getWsUrl(token));
    wsRef.current = ws;
    setConnState("connecting");

    ws.onopen = () => {
      setConnState("connected");
      setAuthNeeded(false);
    };

    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === "assistant_text") {
          setMessages((prev) => [
            ...prev,
            {
              id: safeUuid(),
              role: "assistant",
              content: String(msg.text ?? ""),
              source: (msg.source === "cloud" ? "cloud" : "local") as "cloud" | "local",
              timestamp: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
            },
          ]);
        } else if (msg.type === "proactive_config" && typeof msg.dnd_enabled === "boolean") {
          setDndEnabled(Boolean(msg.dnd_enabled));
        } else if (msg.type === "briefing_card" && msg.briefing) {
          setBriefing(msg.briefing as DeskBriefing);
        } else if (msg.type === "new_chat_started") {
          const g = String(msg.greeting ?? "").trim();
          setMessages(
            g
              ? [
                  {
                    id: safeUuid(),
                    role: "assistant",
                    content: g,
                    source: "local",
                    timestamp: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
                  },
                ]
              : []
          );
        } else if (msg.type === "error") {
          setBanner(String(msg.message ?? "Error"));
        }
      } catch {
        // Ignore invalid WS messages
      }
    };

    ws.onclose = (ev) => {
      setConnState("disconnected");
      if (ev.code === 4401) {
        setAuthNeeded(true);
      }
    };

    return () => {
      ws.close();
    };
  }, [token]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const sendChatText = async (raw: string) => {
    const trimmed = raw.trim();
    if (!trimmed) return;
    setMessages((prev) => [
      ...prev,
      {
        id: safeUuid(),
        role: "user",
        content: trimmed,
        source: "local",
        timestamp: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      },
    ]);

    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "user_text", text: trimmed, session_id: "default", input_mode: "text" }));
      return;
    }

    try {
      const res = await authedFetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: trimmed, session_id: "default" }),
      });
      if (res.ok) {
        const data = await res.json();
        setMessages((prev) => [
          ...prev,
          {
            id: safeUuid(),
            role: "assistant",
            content: String(data.response ?? ""),
            source: data.source === "cloud" ? "cloud" : "local",
            timestamp: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
          },
        ]);
      }
    } catch {
      setBanner("Could not reach Yui backend.");
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const txt = input;
    setInput("");
    sendChatText(txt);
  };

  const handleRemoteControl = async (action: string, vol?: number) => {
    try {
      const res = await authedFetch("/api/remote/control", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, volume: vol }),
      });
      if (res.ok) {
        const d = await res.json();
        if (typeof d.volume === "number") setVolume(d.volume);
      }
    } catch {
      setBanner("Remote control command failed.");
    }
  };

  const handleToggleDnd = async () => {
    const next = !dndEnabled;
    setDndEnabled(next);
    try {
      await authedFetch("/api/proactive/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ dnd_enabled: next }),
      });
    } catch {
      setDndEnabled(!next);
    }
  };

  const handleOpenBriefing = async () => {
    try {
      const res = await authedFetch("/api/proactive/briefing");
      if (res.ok) {
        const data = await res.json();
        setBriefing(data.briefing as DeskBriefing);
      }
    } catch {
      setBanner("Could not load desk briefing.");
    }
  };

  const handleRunRoutine = async (id: string, title: string) => {
    try {
      const res = await authedFetch(`/api/routines/${encodeURIComponent(id)}/run`, { method: "POST" });
      if (res.ok) {
        setBanner(`Activated ${title}`);
        setShowRoutines(false);
      }
    } catch {
      setBanner(`Failed running ${title}`);
    }
  };

  const handleStartSpeech = () => {
    const win = window as unknown as Record<string, new () => {
      lang: string;
      interimResults: boolean;
      onresult: ((ev: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
      onend: (() => void) | null;
      onerror: (() => void) | null;
      start: () => void;
    }>;
    const SR = win.SpeechRecognition || win.webkitSpeechRecognition;
    if (!SR) return;
    const rec = new SR();
    rec.lang = "en-US";
    rec.interimResults = false;
    setListening(true);
    rec.onresult = (ev) => {
      const spoken = ev.results?.[0]?.[0]?.transcript || "";
      if (spoken.trim()) {
        sendChatText(spoken.trim());
      }
    };
    rec.onend = () => setListening(false);
    rec.onerror = () => setListening(false);
    rec.start();
  };

  if (authNeeded) {
    return (
      <div className="min-h-screen w-full bg-[#0b0d17] text-slate-100 flex items-center justify-center p-6">
        <div className="w-full max-w-sm rounded-3xl bg-[#121526] border border-cyan-400/30 p-6 space-y-4 shadow-[0_0_40px_rgba(34,211,238,0.12)]">
          <div className="flex items-center gap-2.5 text-cyan-200">
            <Lock className="w-5 h-5" />
            <h1 className="text-base font-bold tracking-wider" style={{ fontFamily: "var(--font-heading)" }}>
              PAIR WITH YUI
            </h1>
          </div>
          <p className="text-xs text-slate-400 leading-relaxed">
            Scan the QR code from your PC at <span className="text-cyan-200">/remote</span> or paste your 32-char Yui access token below.
          </p>
          <input
            type="password"
            value={tokenDraft}
            onChange={(e) => setTokenDraft(e.target.value)}
            placeholder="Paste Yui access token..."
            className="w-full px-3.5 py-2.5 rounded-xl bg-[#0b0d17] border border-white/15 focus:border-cyan-400/60 focus:outline-none text-sm text-slate-100"
          />
          <button
            type="button"
            onClick={() => {
              const cleaned = tokenDraft.trim();
              if (!cleaned) return;
              localStorage.setItem("yui_mobile_token", cleaned);
              setToken(cleaned);
              setAuthNeeded(false);
            }}
            className="w-full py-2.5 rounded-xl bg-gradient-to-r from-cyan-500/85 to-purple-500/85 text-xs font-bold text-slate-950 flex items-center justify-center gap-1.5 cursor-pointer"
          >
            <KeyRound className="w-4 h-4" />
            <span>Connect Companion</span>
          </button>
        </div>
      </div>
    );
  }

  return (
    <div
      className="min-h-dvh h-dvh w-full flex flex-col bg-[#0b0d17] text-slate-100"
      style={{
        paddingTop: "env(safe-area-inset-top)",
        paddingBottom: "env(safe-area-inset-bottom)",
      }}
    >
      {/* Mobile Header */}
      <header className="px-4 py-3 bg-[#121526]/95 border-b border-white/10 flex items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-2">
          <span
            className="text-sm font-bold tracking-widest bg-gradient-to-r from-cyan-300 to-purple-300 bg-clip-text text-transparent"
            style={{ fontFamily: "var(--font-heading)" }}
          >
            PROJECT YUI
          </span>
          <span
            className={`w-2 h-2 rounded-full ${
              connState === "connected" ? "bg-emerald-400" : connState === "connecting" ? "bg-amber-400" : "bg-rose-400"
            }`}
          />
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={handleOpenBriefing}
            className="px-2.5 py-1 rounded-xl bg-cyan-500/15 border border-cyan-400/35 text-[11px] font-medium text-cyan-200 inline-flex items-center gap-1 cursor-pointer"
          >
            <Sparkles className="w-3 h-3" />
            <span>Briefing</span>
          </button>

          <button
            type="button"
            onClick={handleToggleDnd}
            className={`p-1.5 rounded-xl border cursor-pointer ${
              dndEnabled
                ? "bg-amber-500/20 border-amber-400/45 text-amber-200"
                : "bg-white/5 border-white/10 text-slate-300"
            }`}
            aria-label="Toggle Do Not Disturb"
          >
            {dndEnabled ? <BellOff className="w-3.5 h-3.5" /> : <Moon className="w-3.5 h-3.5" />}
          </button>

          <button
            type="button"
            onClick={() => {
              if (wsRef.current?.readyState === WebSocket.OPEN) {
                wsRef.current.send(JSON.stringify({ type: "new_chat" }));
              }
            }}
            className="p-1.5 rounded-xl bg-white/5 border border-white/10 text-cyan-200 cursor-pointer"
            aria-label="New chat"
          >
            <MessageSquarePlus className="w-3.5 h-3.5" />
          </button>
        </div>
      </header>

      {/* Quick PC Remote Strip */}
      <div className="px-4 py-2.5 bg-[#0e1120] border-b border-white/8 flex flex-wrap items-center justify-between gap-2 shrink-0 text-xs">
        <div className="flex items-center gap-2 text-[11px] text-slate-300">
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg bg-white/5 border border-white/10">
            <Cpu className="w-3 h-3 text-cyan-300" />
            <span>{stats ? `${Math.round(stats.cpu_percent)}% · RAM ${Math.round(stats.ram_percent)}%` : "PC Ready"}</span>
          </span>
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => handleRemoteControl("play_pause")}
            className="p-1.5 rounded-lg bg-white/5 hover:bg-white/10 border border-white/10 text-cyan-200 cursor-pointer"
            aria-label="Play/Pause PC media"
          >
            <Play className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => handleRemoteControl("mute")}
            className="p-1.5 rounded-lg bg-white/5 hover:bg-white/10 border border-white/10 text-purple-200 cursor-pointer"
            aria-label="Toggle Mute"
          >
            {volume === 0 ? <VolumeX className="w-3.5 h-3.5" /> : <Volume2 className="w-3.5 h-3.5" />}
          </button>
          <input
            type="range"
            min={0}
            max={100}
            value={volume}
            onChange={(e) => {
              const v = Number(e.target.value);
              setVolume(v);
              handleRemoteControl("set_volume", v);
            }}
            className="w-20 accent-cyan-400"
            aria-label="PC Volume"
          />
          <button
            type="button"
            onClick={() => setShowRoutines((v) => !v)}
            className="px-2 py-1 rounded-lg bg-purple-500/15 border border-purple-400/35 text-[11px] text-purple-200 inline-flex items-center gap-1 cursor-pointer"
          >
            <Workflow className="w-3 h-3" />
            <span>Routines</span>
          </button>
        </div>
      </div>

      {/* Drawers & Notices */}
      {banner && (
        <div className="px-4 py-2 bg-cyan-500/15 border-b border-cyan-400/30 flex items-center justify-between text-xs text-cyan-100">
          <span>{banner}</span>
          <button type="button" onClick={() => setBanner(null)} className="p-0.5 cursor-pointer">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {showRoutines && (
        <div className="px-4 py-3 bg-[#121526] border-b border-white/10 flex flex-wrap gap-2">
          {routines.map((r) => (
            <button
              key={r.id}
              type="button"
              onClick={() => handleRunRoutine(r.id, r.title)}
              className="px-3 py-1.5 rounded-xl bg-purple-500/15 hover:bg-purple-500/25 border border-purple-400/30 text-xs text-purple-100 cursor-pointer"
            >
              {r.title}
            </button>
          ))}
        </div>
      )}

      {briefing && (
        <div className="mx-4 mt-3 p-3.5 rounded-2xl bg-[#121526] border border-cyan-400/30 space-y-2 text-xs">
          <div className="flex items-center justify-between text-cyan-200 font-semibold">
            <span style={{ fontFamily: "var(--font-heading)" }}>DESK BRIEFING</span>
            <button type="button" onClick={() => setBriefing(null)} className="p-0.5 cursor-pointer">
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
          <p className="text-slate-200 leading-relaxed">{briefing.summary_text}</p>
        </div>
      )}

      {/* Message Stream */}
      <div className="flex-1 overflow-y-auto px-4 py-4 space-y-3">
        {messages.length === 0 && (
          <div className="text-center text-xs text-slate-500 py-10">
            Connected cleanly to your desk companion. Type or tap mic below.
          </div>
        )}
        {messages.map((m) => (
          <div key={m.id} className={`flex flex-col ${m.role === "user" ? "items-end" : "items-start"}`}>
            <div
              className={`max-w-[85%] px-3.5 py-2.5 rounded-2xl text-sm leading-relaxed whitespace-pre-wrap ${
                m.role === "user"
                  ? "bg-cyan-500/20 border border-cyan-400/35 text-slate-100 rounded-br-sm"
                  : "bg-[#121526] border border-white/10 text-slate-200 rounded-bl-sm"
              }`}
            >
              {m.content}
            </div>
            <span className="text-[10px] text-slate-500 mt-1 px-1">{m.timestamp}</span>
          </div>
        ))}
        <div ref={bottomRef} />
      </div>

      {/* Touch Input Bar */}
      <form
        onSubmit={handleSubmit}
        className="px-4 py-3 bg-[#121526]/95 border-t border-white/10 flex items-center gap-2 shrink-0"
      >
        {speechSupported && (
          <button
            type="button"
            onClick={handleStartSpeech}
            className={`p-2.5 rounded-xl border cursor-pointer ${
              listening
                ? "bg-rose-500/25 border-rose-400/50 text-rose-200 animate-pulse"
                : "bg-white/5 border-white/12 text-cyan-300"
            }`}
            aria-label="Speak message"
          >
            {listening ? <MicOff className="w-4 h-4" /> : <Mic className="w-4 h-4" />}
          </button>
        )}
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Message Yui remotely..."
          className="flex-1 px-4 py-2.5 rounded-xl bg-[#0b0d17] border border-white/12 focus:border-cyan-400/60 focus:outline-none text-sm text-slate-100 placeholder:text-slate-500"
        />
        <button
          type="submit"
          className="p-2.5 rounded-xl bg-gradient-to-r from-cyan-500/85 to-purple-500/85 text-slate-950 cursor-pointer"
          aria-label="Send message"
        >
          <Send className="w-4 h-4" />
        </button>
      </form>
    </div>
  );
}
