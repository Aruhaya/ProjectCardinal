import { FormEvent, useState } from "react";
import { Mic, MicOff, Send } from "lucide-react";
import type { AssistantState } from "../types";

interface InputBarProps {
  connectionStatus: "connecting" | "connected" | "disconnected";
  assistantState: AssistantState;
  onSend: (text: string) => void;
  onToggleMic: () => void;
}

export function InputBar({
  connectionStatus,
  assistantState,
  onSend,
  onToggleMic,
}: InputBarProps) {
  const [text, setText] = useState("");

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!text.trim()) return;
    onSend(text);
    setText("");
  };

  const isListening = assistantState === "listening";

  return (
    <div className="p-3 border-t border-white/10 bg-[#0d0d16]/90 backdrop-blur-xl">
      <form onSubmit={handleSubmit} className="flex items-center gap-2">
        <button
          type="button"
          onClick={onToggleMic}
          title={isListening ? "Stop listening" : "Push to talk"}
          className={`p-2.5 rounded-xl border transition-all cursor-pointer ${
            isListening
              ? "bg-cyan-500/25 border-cyan-400 text-cyan-300 animate-pulse"
              : "bg-white/5 border-white/10 text-slate-400 hover:text-cyan-300 hover:border-cyan-500/40"
          }`}
        >
          {isListening ? (
            <Mic className="w-4 h-4" />
          ) : (
            <MicOff className="w-4 h-4" />
          )}
        </button>

        <input
          type="text"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Message Yui..."
          className="flex-1 bg-white/5 border border-white/10 rounded-xl px-3.5 py-2 text-sm text-slate-100 placeholder-slate-500 focus:outline-none focus:border-cyan-500/50 transition-colors"
        />

        <button
          type="submit"
          disabled={!text.trim() || connectionStatus !== "connected"}
          className="p-2.5 rounded-xl bg-cyan-500/20 border border-cyan-500/40 text-cyan-300 hover:bg-cyan-500/30 disabled:opacity-40 disabled:cursor-not-allowed transition-all cursor-pointer"
        >
          <Send className="w-4 h-4" />
        </button>
      </form>

      <div className="flex items-center justify-between mt-2 px-1 text-[10px] text-slate-500">
        <div className="flex items-center gap-1.5">
          <span
            className={`w-1.5 h-1.5 rounded-full ${
              connectionStatus === "connected"
                ? "bg-emerald-400"
                : connectionStatus === "connecting"
                ? "bg-amber-400 animate-pulse"
                : "bg-rose-500"
            }`}
          />
          <span className="capitalize">{connectionStatus}</span>
        </div>
        <span className="uppercase tracking-wider">{assistantState}</span>
      </div>
    </div>
  );
}
