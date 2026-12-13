import { useEffect, useRef, useState } from "react";
import {
  Check,
  Copy,
  CornerDownLeft,
  MessageSquarePlus,
  Send,
  Sparkles,
  Wand2,
  X,
} from "lucide-react";
import type { SummonOpenPayload } from "../types";
import { safeCopyText } from "../utils/clipboard";

function getApiBase(): string {
  if (typeof window !== "undefined" && window.location.origin.includes(":8321")) {
    return window.location.origin;
  }
  return "http://localhost:8321";
}

export function SummonPill() {
  const [payload, setPayload] = useState<SummonOpenPayload>({
    text: "",
    source_hwnd: 0,
    source_title: "",
  });
  const [customPrompt, setCustomPrompt] = useState<string>("");
  const [result, setResult] = useState<string>("");
  const [replacementText, setReplacementText] = useState<string>("");
  const [canReplace, setCanReplace] = useState<boolean>(false);
  const [sourcesChecked, setSourcesChecked] = useState<string[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [copied, setCopied] = useState<boolean>(false);
  const [sentToChat, setSentToChat] = useState<boolean>(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const unsub = window.yuiOverlay?.onSummonOpen?.((incoming) => {
      setPayload({
        text: incoming?.text ?? "",
        source_hwnd: Number(incoming?.source_hwnd ?? 0),
        source_title: incoming?.source_title ?? "",
      });
      setResult("");
      setReplacementText("");
      setCanReplace(false);
      setSourcesChecked([]);
      setCustomPrompt("");
      setCopied(false);
      setSentToChat(false);
    });
    return unsub;
  }, []);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        window.yuiOverlay?.hideSummonWindow?.();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const runAction = async (
    action: "explain" | "fix" | "summarize" | "ask",
    askPrompt?: string
  ) => {
    setLoading(true);
    setCopied(false);
    setSentToChat(false);
    try {
      const res = await fetch(`${getApiBase()}/api/summon/run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action,
          text: payload.text,
          custom_prompt: askPrompt ?? customPrompt,
          source_title: payload.source_title,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setResult(String(data.result ?? ""));
      setReplacementText(String(data.replacement_text ?? data.result ?? ""));
      setCanReplace(Boolean(data.can_replace));
      setSourcesChecked(Array.isArray(data.sources_checked) ? data.sources_checked : []);
    } catch {
      setResult("Could not process snippet right now.");
      setReplacementText("");
      setCanReplace(false);
      setSourcesChecked([]);
    } finally {
      setLoading(false);
    }
  };

  const handleCopy = async () => {
    if (!result) return;
    const ok = await safeCopyText(result);
    if (ok) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    }
  };

  const handleReplace = async () => {
    const pasteVal = replacementText || result;
    if (!pasteVal) return;
    const req = {
      source_hwnd: payload.source_hwnd,
      replacement_text: pasteVal,
    };
    if (window.yuiOverlay?.replaceInSourceWindow) {
      await window.yuiOverlay.replaceInSourceWindow(req);
    } else {
      await fetch(`${getApiBase()}/api/summon/replace`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(req),
      }).catch(() => {});
    }
  };

  const handleSendToMainChat = async () => {
    if (!result && !payload.text) return;
    try {
      await fetch(`${getApiBase()}/api/summon/send-to-chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          snippet: payload.text,
          result,
        }),
      });
      setSentToChat(true);
    } catch {
      // Ignore network errors
    }
  };

  const previewLine = payload.text
    ? payload.text.replace(/\s+/g, " ").trim()
    : "No text selected — type a quick question below";

  return (
    <div className="h-screen w-screen flex items-start justify-start p-1.5 bg-transparent select-none">
      <div className="w-full max-h-[308px] flex flex-col rounded-2xl bg-[#10101d]/95 backdrop-blur-2xl border border-cyan-400/30 shadow-[0_12px_36px_rgba(0,0,0,0.65)] overflow-hidden text-slate-100">
        {/* Micro Header */}
        <div className="px-3 py-2 border-b border-white/10 bg-[#0b0b15]/90 flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 min-w-0">
            <Sparkles className="w-3.5 h-3.5 text-cyan-300 shrink-0" />
            <span
              className="text-[10px] font-bold tracking-wider text-cyan-100 truncate"
              style={{ fontFamily: "var(--font-heading)" }}
            >
              YUI SUMMON
            </span>
            {payload.source_title && (
              <span className="text-[10px] text-slate-400 truncate">
                · {payload.source_title}
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={() => window.yuiOverlay?.hideSummonWindow?.()}
            aria-label="Close Summon Pill"
            className="p-0.5 rounded-md hover:bg-white/10 text-slate-400 hover:text-slate-100 cursor-pointer"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>

        {/* Captured 1-line Snippet Preview */}
        <div className="px-3 py-1.5 bg-white/[0.03] border-b border-white/8 text-[11px] text-slate-300 truncate font-mono">
          {previewLine}
        </div>

        {/* Action Chips */}
        <div className="px-3 py-2 flex flex-wrap items-center gap-1.5 border-b border-white/8">
          <button
            type="button"
            disabled={loading}
            onClick={() => runAction("explain")}
            className="px-2.5 py-1 rounded-full text-[11px] font-medium bg-cyan-500/15 hover:bg-cyan-500/25 border border-cyan-400/35 text-cyan-200 transition-colors cursor-pointer disabled:opacity-50"
          >
            Explain
          </button>
          <button
            type="button"
            disabled={loading}
            onClick={() => runAction("fix")}
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-medium bg-purple-500/15 hover:bg-purple-500/25 border border-purple-400/35 text-purple-200 transition-colors cursor-pointer disabled:opacity-50"
          >
            <Wand2 className="w-3 h-3" />
            <span>Fix / Rewrite</span>
          </button>
          <button
            type="button"
            disabled={loading}
            onClick={() => runAction("summarize")}
            className="px-2.5 py-1 rounded-full text-[11px] font-medium bg-amber-500/15 hover:bg-amber-500/25 border border-amber-400/35 text-amber-200 transition-colors cursor-pointer disabled:opacity-50"
          >
            Summarize
          </button>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              runAction("ask", customPrompt);
            }}
            className="flex-1 min-w-[140px] flex items-center gap-1"
          >
            <input
              ref={inputRef}
              type="text"
              value={customPrompt}
              onChange={(e) => setCustomPrompt(e.target.value)}
              placeholder="Ask Yui..."
              className="w-full px-2.5 py-1 rounded-full bg-[#090912] border border-white/15 focus:border-cyan-400/50 focus:outline-none text-[11px] text-slate-100 placeholder:text-slate-500"
            />
            <button
              type="submit"
              disabled={loading}
              aria-label="Submit Ask Yui"
              className="p-1 rounded-full bg-cyan-500/20 hover:bg-cyan-500/30 border border-cyan-400/35 text-cyan-200 cursor-pointer disabled:opacity-50"
            >
              <Send className="w-3 h-3" />
            </button>
          </form>
        </div>

        {/* Result Area */}
        <div className="flex-1 min-h-0 overflow-y-auto px-3 py-2 text-xs leading-relaxed text-slate-200 space-y-1.5">
          {sourcesChecked.length > 0 && (
            <div className="flex flex-wrap items-center gap-1">
              {sourcesChecked.includes("diary") && (
                <span className="px-2 py-0.5 rounded-full text-[9px] font-medium bg-amber-500/15 border border-amber-400/35 text-amber-200">
                  Checked Diary
                </span>
              )}
              {sourcesChecked.includes("memory") && (
                <span className="px-2 py-0.5 rounded-full text-[9px] font-medium bg-purple-500/15 border border-purple-400/35 text-purple-200">
                  Checked Memory
                </span>
              )}
            </div>
          )}
          {loading ? (
            <div className="text-cyan-300/80 animate-pulse">Thinking...</div>
          ) : result ? (
            <div className="whitespace-pre-wrap break-words select-text">{result}</div>
          ) : (
            <div className="text-[11px] text-slate-500">
              Pick an action above or press <kbd className="px-1 py-0.5 rounded bg-white/10 text-slate-300">Esc</kbd> to dismiss.
            </div>
          )}
        </div>

        {/* Result Footer Actions */}
        {result && !loading && (
          <div className="px-3 py-1.5 border-t border-white/10 bg-[#0b0b15]/90 flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={handleCopy}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white/8 hover:bg-white/15 border border-white/10 text-[11px] text-slate-200 cursor-pointer"
            >
              {copied ? <Check className="w-3 h-3 text-emerald-300" /> : <Copy className="w-3 h-3" />}
              <span>{copied ? "Copied" : "Copy"}</span>
            </button>

            {(canReplace || payload.source_hwnd > 0) && (
              <button
                type="button"
                onClick={handleReplace}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-purple-500/20 hover:bg-purple-500/30 border border-purple-400/35 text-[11px] text-purple-200 cursor-pointer"
              >
                <CornerDownLeft className="w-3 h-3" />
                <span>Replace in Place</span>
              </button>
            )}

            <button
              type="button"
              onClick={handleSendToMainChat}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-cyan-500/18 hover:bg-cyan-500/28 border border-cyan-400/35 text-[11px] text-cyan-200 cursor-pointer ml-auto"
            >
              <MessageSquarePlus className="w-3 h-3" />
              <span>{sentToChat ? "Sent" : "Send to Main Chat"}</span>
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
