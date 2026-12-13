import { useEffect, useRef } from "react";
import { CalendarClock, Check, Clock, ShieldAlert, Sparkles, X } from "lucide-react";
import type { ChatMessage } from "../types";

interface ChatPanelProps {
  messages: ChatMessage[];
  onToolRespond: (id: string, approved: boolean) => void;
}

function renderMessageContent(content: string) {
  const parts = content.split(/(```[\s\S]*?```)/g);
  return parts.map((part, idx) => {
    if (part.startsWith("```") && part.endsWith("```")) {
      const code = part.replace(/^```[a-zA-Z]*\n?/, "").replace(/```$/, "");
      return (
        <pre key={idx} className="chat-code-block my-2">
          <code>{code}</code>
        </pre>
      );
    }
    const inlineParts = part.split(/(`[^`]+`|\*[^*\n]+\*)/g);
    return (
      <span key={idx}>
        {inlineParts.map((sub, j) => {
          if (sub.startsWith("`") && sub.endsWith("`")) {
            return (
              <code key={j} className="chat-inline-code">
                {sub.slice(1, -1)}
              </code>
            );
          }
          if (sub.startsWith("*") && sub.endsWith("*") && sub.length > 2) {
            return (
              <em key={j} className="italic text-cyan-200 font-medium">
                {sub.slice(1, -1)}
              </em>
            );
          }
          return sub;
        })}
      </span>
    );
  });
}

export function ChatPanel({ messages, onToolRespond }: ChatPanelProps) {
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  return (
    <div className="flex-1 overflow-y-auto px-4 py-3 space-y-3 min-h-0">
      {messages.length === 0 && (
        <div className="text-center text-xs text-slate-500 py-8">
          Say <span className="text-cyan-400 font-medium">"Hey Jarvis"</span>, press{" "}
          <kbd className="px-1.5 py-0.5 rounded bg-white/10 text-slate-300">
            Ctrl+Shift+Y
          </kbd>
          , or type below.
        </div>
      )}

      {messages.map((msg) => {
        if (msg.briefing) {
          const br = msg.briefing;
          return (
            <div
              key={msg.id}
              className="rounded-2xl p-3.5 border border-cyan-400/30 bg-[#121526]/95 space-y-2.5 shadow-[0_0_24px_rgba(34,211,238,0.08)]"
            >
              <div className="flex items-center justify-between gap-2 text-[11px] font-semibold text-cyan-200">
                <span className="inline-flex items-center gap-1.5" style={{ fontFamily: "var(--font-heading)" }}>
                  <Sparkles className="w-3.5 h-3.5 text-purple-300" />
                  <span>DESK BRIEFING</span>
                </span>
                <span className="text-[10px] text-slate-400">{msg.timestamp}</span>
              </div>

              {br.deadlines.length > 0 && (
                <div className="space-y-1">
                  {br.deadlines.map((d, idx) => (
                    <div key={`dl-${idx}`} className="flex items-center justify-between gap-2 text-xs text-slate-200 bg-white/[0.03] px-2.5 py-1 rounded-lg">
                      <span className="inline-flex items-center gap-1.5 truncate">
                        <CalendarClock className="w-3 h-3 text-amber-300 shrink-0" />
                        <span className="truncate">{d.title}</span>
                      </span>
                      {d.due && <span className="text-[10px] text-amber-200 shrink-0">{d.due}</span>}
                    </div>
                  ))}
                </div>
              )}

              {br.reminders.length > 0 && (
                <div className="text-xs text-purple-200">
                  Reminders: {br.reminders.map((r) => r.title).join(", ")}
                </div>
              )}

              {br.last_thread?.open_threads && (
                <div className="text-[11px] text-slate-300">
                  Open thread: {br.last_thread.open_threads}
                </div>
              )}

              {br.alerts.length > 0 && (
                <div className="text-[11px] text-rose-300 font-medium">
                  {br.alerts.join(" · ")}
                </div>
              )}

              {br.deadlines.length === 0 && br.reminders.length === 0 && !br.last_thread?.open_threads && br.alerts.length === 0 && (
                <p className="text-xs text-slate-300">{br.summary_text}</p>
              )}
            </div>
          );
        }

        if (msg.toolExecution) {
          const ex = msg.toolExecution;
          return (
            <div key={msg.id} className="flex items-center justify-start">
              <div
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-[11px] font-medium ${
                  ex.success
                    ? "border-emerald-400/30 bg-emerald-500/10 text-emerald-300"
                    : "border-rose-400/30 bg-rose-500/10 text-rose-300"
                }`}
              >
                {ex.success ? <Check className="w-3 h-3" /> : <X className="w-3 h-3" />}
                <span>{ex.label}</span>
              </div>
            </div>
          );
        }

        if (msg.toolConfirmation) {
          const tool = msg.toolConfirmation;
          if (tool.status !== "pending") {
            const pillClass =
              tool.status === "confirmed"
                ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                : tool.status === "denied"
                ? "border-rose-500/30 bg-rose-500/10 text-rose-300"
                : "border-slate-500/30 bg-slate-500/10 text-slate-400";
            return (
              <div key={msg.id} className="flex items-center justify-start">
                <div
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-[11px] font-medium ${pillClass}`}
                >
                  {tool.status === "confirmed" && <Check className="w-3 h-3" />}
                  {tool.status === "denied" && <X className="w-3 h-3" />}
                  {tool.status === "expired" && <Clock className="w-3 h-3" />}
                  <span>
                    {tool.name}:{" "}
                    {tool.status === "confirmed"
                      ? "Approved"
                      : tool.status === "denied"
                      ? "Denied"
                      : "Expired"}
                  </span>
                </div>
              </div>
            );
          }

          return (
            <div
              key={msg.id}
              className="glass rounded-xl p-3 border border-amber-500/40 bg-amber-500/5 space-y-2"
            >
              <div className="flex items-center gap-2 text-amber-400 text-xs font-semibold">
                <ShieldAlert className="w-4 h-4 shrink-0" />
                <span className="truncate">Action Confirmation: {tool.name}</span>
              </div>
              <p className="text-xs text-slate-300 leading-snug">{tool.description}</p>
              <div className="flex items-center gap-2 pt-0.5">
                <button
                  type="button"
                  onClick={() => onToolRespond(tool.id, true)}
                  className="flex-1 flex items-center justify-center gap-1.5 py-1.5 px-2 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-500/40 text-emerald-300 text-xs font-medium transition-colors cursor-pointer"
                >
                  <Check className="w-3.5 h-3.5" />
                  Approve
                </button>
                <button
                  type="button"
                  onClick={() => onToolRespond(tool.id, false)}
                  className="flex-1 flex items-center justify-center gap-1.5 py-1.5 px-2 rounded-lg bg-rose-500/20 hover:bg-rose-500/30 border border-rose-500/40 text-rose-300 text-xs font-medium transition-colors cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                  Deny
                </button>
              </div>
            </div>
          );
        }

        const isUser = msg.role === "user";
        return (
          <div
            key={msg.id}
            className={`flex flex-col ${isUser ? "items-end" : "items-start"}`}
          >
            <div
              className={`max-w-[85%] rounded-2xl px-3.5 py-2.5 text-sm leading-relaxed ${
                isUser
                  ? "bg-cyan-500/15 border border-cyan-500/30 text-slate-100 rounded-br-sm"
                  : "glass text-slate-200 rounded-bl-sm"
              }`}
            >
              <div className="whitespace-pre-wrap break-words">
                {renderMessageContent(msg.content)}
              </div>
            </div>
            <div className="flex items-center gap-2 mt-1 px-1 text-[10px] text-slate-500">
              <span>{msg.timestamp}</span>
              {!isUser && (
                <span
                  className={
                    msg.source === "live"
                      ? "text-fuchsia-300"
                      : msg.source === "focus"
                      ? "text-amber-300"
                      : msg.source === "cloud"
                      ? "text-purple-400"
                      : "text-emerald-400"
                  }
                >
                  {msg.source === "live"
                    ? "⚡ Live"
                    : msg.source === "focus"
                    ? "🛡️ Focus Guard"
                    : msg.source === "cloud"
                    ? "☁️ Cloud"
                    : "🏠 Local"}
                </span>
              )}
            </div>
          </div>
        );
      })}

      <div ref={bottomRef} />
    </div>
  );
}
