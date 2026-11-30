import { useEffect, useRef } from "react";
import { Check, ShieldAlert, X } from "lucide-react";
import type { ChatMessage, ToolConfirmation } from "../types";

interface ChatPanelProps {
  messages: ChatMessage[];
  pendingTools: ToolConfirmation[];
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
    const inlineParts = part.split(/(`[^`]+`)/g);
    return (
      <span key={idx}>
        {inlineParts.map((sub, j) =>
          sub.startsWith("`") && sub.endsWith("`") ? (
            <code key={j} className="chat-inline-code">
              {sub.slice(1, -1)}
            </code>
          ) : (
            sub
          )
        )}
      </span>
    );
  });
}

export function ChatPanel({
  messages,
  pendingTools,
  onToolRespond,
}: ChatPanelProps) {
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, pendingTools]);

  return (
    <div className="flex-1 overflow-y-auto px-4 py-3 space-y-3 min-h-0">
      {messages.length === 0 && (
        <div className="text-center text-xs text-slate-500 py-8">
          Say <span className="text-cyan-400 font-medium">"Hey Yui"</span>, press{" "}
          <kbd className="px-1.5 py-0.5 rounded bg-white/10 text-slate-300">
            Ctrl+Shift+Y
          </kbd>
          , or type below.
        </div>
      )}

      {messages.map((msg) => {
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
                    msg.source === "cloud"
                      ? "text-purple-400"
                      : "text-emerald-400"
                  }
                >
                  {msg.source === "cloud" ? "☁️ Cloud" : "🏠 Local"}
                </span>
              )}
            </div>
          </div>
        );
      })}

      {pendingTools.map((tool) => (
        <div
          key={tool.id}
          className="glass rounded-xl p-3 border border-amber-500/40 bg-amber-500/5 space-y-2"
        >
          <div className="flex items-center gap-2 text-amber-400 text-xs font-semibold">
            <ShieldAlert className="w-4 h-4" />
            <span>Action Confirmation: {tool.name}</span>
          </div>
          <p className="text-xs text-slate-300">{tool.description}</p>
          <pre className="text-[11px] bg-black/40 rounded p-2 text-slate-400 overflow-x-auto">
            {JSON.stringify(tool.arguments, null, 2)}
          </pre>

          {tool.status === "pending" ? (
            <div className="flex items-center gap-2 pt-1">
              <button
                onClick={() => onToolRespond(tool.id, true)}
                className="flex-1 flex items-center justify-center gap-1.5 py-1.5 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-500/40 text-emerald-300 text-xs font-medium transition-colors cursor-pointer"
              >
                <Check className="w-3.5 h-3.5" />
                Confirm
              </button>
              <button
                onClick={() => onToolRespond(tool.id, false)}
                className="flex-1 flex items-center justify-center gap-1.5 py-1.5 rounded-lg bg-rose-500/20 hover:bg-rose-500/30 border border-rose-500/40 text-rose-300 text-xs font-medium transition-colors cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
                Deny
              </button>
            </div>
          ) : (
            <div
              className={`text-[11px] font-medium ${
                tool.status === "confirmed"
                  ? "text-emerald-400"
                  : "text-rose-400"
              }`}
            >
              {tool.status === "confirmed" ? "✓ Approved" : "✕ Denied"}
            </div>
          )}
        </div>
      ))}

      <div ref={bottomRef} />
    </div>
  );
}
