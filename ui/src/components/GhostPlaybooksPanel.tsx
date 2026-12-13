import { useCallback, useEffect, useState } from "react";
import {
  ArrowRight,
  Bot,
  CircleDot,
  Hand,
  Sparkles,
  Square,
  Trash2,
  X,
} from "lucide-react";

export interface GhostPlaybookStep {
  action: string;
  element_name?: string;
  control_type?: string;
  role_hint?: string;
  automation_id?: string;
  text_template?: string;
  keys?: string[];
  press_enter?: boolean;
}

export interface GhostPlaybook {
  id: string;
  name: string;
  description?: string;
  trigger_examples?: string[];
  target_app?: string;
  parameters?: string[];
  steps: GhostPlaybookStep[];
  source?: string;
  success_count?: number;
}

interface GhostTrainingStatus {
  active: boolean;
  name?: string;
  step_count?: number;
  sample_param?: string;
}

interface GhostPlaybooksPanelProps {
  apiBase: string;
}

export function GhostPlaybooksPanel({ apiBase }: GhostPlaybooksPanelProps) {
  const [playbooks, setPlaybooks] = useState<GhostPlaybook[]>([]);
  const [training, setTraining] = useState<GhostTrainingStatus>({ active: false });
  const [skillName, setSkillName] = useState<string>("");
  const [sampleParam, setSampleParam] = useState<string>("");
  const [triggersText, setTriggersText] = useState<string>("");
  const [starting, setStarting] = useState<boolean>(false);
  const [stopping, setStopping] = useState<boolean>(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const loadPlaybooks = useCallback(async () => {
    try {
      const res = await fetch(`${apiBase}/api/ghost/playbooks`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setPlaybooks(Array.isArray(data.playbooks) ? data.playbooks : []);
      if (data.training) {
        setTraining(data.training);
      }
    } catch {
      setFeedback({ kind: "err", text: "Could not load Ghost playbooks from Yui backend." });
    }
  }, [apiBase]);

  useEffect(() => {
    loadPlaybooks();
  }, [loadPlaybooks]);

  useEffect(() => {
    if (!training.active) return;
    const timer = window.setInterval(loadPlaybooks, 1500);
    return () => window.clearInterval(timer);
  }, [training.active, loadPlaybooks]);

  const handleStartTraining = async () => {
    if (!skillName.trim()) {
      setFeedback({ kind: "err", text: "Enter a skill name before starting Watch Me Do It." });
      return;
    }
    setFeedback(null);
    setStarting(true);
    try {
      const triggerExamples = triggersText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await fetch(`${apiBase}/api/ghost/train/start`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: skillName.trim(),
          description: `User-taught skill: ${skillName.trim()}`,
          sample_param: sampleParam.trim(),
          trigger_examples: triggerExamples.length > 0 ? triggerExamples : undefined,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setTraining({ active: true, name: skillName.trim(), step_count: 0, sample_param: sampleParam.trim() });
      setFeedback({
        kind: "ok",
        text: `Recording '${skillName.trim()}' — switch to your target window, perform the steps once, then press ESC or click Stop & Save.`,
      });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Could not start recording: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    } finally {
      setStarting(false);
    }
  };

  const handleStopTraining = async () => {
    setStopping(true);
    setFeedback(null);
    try {
      const res = await fetch(`${apiBase}/api/ghost/train/stop`, { method: "POST" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setTraining({ active: false });
      await loadPlaybooks();
      if (data.saved && data.playbook) {
        setFeedback({
          kind: "ok",
          text: `Saved '${data.playbook.name}' (${data.steps_recorded ?? data.playbook.steps?.length ?? 0} steps). Ready for replay.`,
        });
        setSkillName("");
        setSampleParam("");
        setTriggersText("");
      } else {
        setFeedback({
          kind: "err",
          text: "Stopped recording, but no desktop actions outside Yui were captured.",
        });
      }
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Stop recording failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    } finally {
      setStopping(false);
    }
  };

  const handleDeleteConfirmed = async (id: string) => {
    try {
      const res = await fetch(`${apiBase}/api/ghost/playbooks/${encodeURIComponent(id)}`, {
        method: "DELETE",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setConfirmDeleteId(null);
      await loadPlaybooks();
      setFeedback({ kind: "ok", text: `Deleted Ghost playbook '${id}'.` });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Delete failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    }
  };

  return (
    <div className="space-y-7 pb-8">
      {feedback && (
        <div
          className={`px-4 py-3 rounded-2xl border text-sm flex items-center justify-between gap-3 ${
            feedback.kind === "ok"
              ? "bg-emerald-500/12 border-emerald-400/35 text-emerald-200"
              : "bg-rose-500/12 border-rose-400/35 text-rose-200"
          }`}
        >
          <span>{feedback.text}</span>
          <button
            type="button"
            onClick={() => setFeedback(null)}
            className="p-1 rounded-lg hover:bg-white/10 cursor-pointer"
            aria-label="Dismiss notification"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* Teach New Skill Card */}
      <section className="rounded-3xl bg-[#121220]/90 border border-white/10 p-6 shadow-[0_0_50px_rgba(34,211,238,0.08)] space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2
              className="text-sm font-bold tracking-wider text-cyan-200 flex items-center gap-2"
              style={{ fontFamily: "var(--font-heading)" }}
            >
              <Hand className="w-4 h-4 text-rose-300" />
              <span>TEACH NEW SKILL (WATCH ME DO IT)</span>
            </h2>
            <p className="text-xs text-slate-400 mt-1">
              Click Start Watching, demonstrate the workflow once in any app, then press{" "}
              <span className="text-rose-200 font-semibold">ESC</span> to save.
            </p>
          </div>
          {training.active && (
            <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-rose-500/20 border border-rose-400/45 text-xs text-rose-200">
              <CircleDot className="w-3.5 h-3.5 animate-pulse text-rose-300" />
              <span>Recording ({training.step_count ?? 0} steps) — ESC to Save</span>
            </span>
          )}
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <label className="block space-y-1.5">
            <span className="text-xs font-medium text-slate-300">Skill Name</span>
            <input
              type="text"
              value={skillName}
              onChange={(e) => setSkillName(e.target.value)}
              placeholder="e.g. Search YouTube"
              className="w-full px-3.5 py-2.5 rounded-xl bg-[#0a0a14] border border-white/12 focus:border-cyan-400/60 focus:outline-none text-sm text-slate-100 placeholder:text-slate-500"
            />
          </label>

          <label className="block space-y-1.5">
            <span className="text-xs font-medium text-slate-300">Optional Sample Query</span>
            <input
              type="text"
              value={sampleParam}
              onChange={(e) => setSampleParam(e.target.value)}
              placeholder="e.g. redbull → becomes {{query}}"
              className="w-full px-3.5 py-2.5 rounded-xl bg-[#0a0a14] border border-white/12 focus:border-purple-400/60 focus:outline-none text-sm text-slate-100 placeholder:text-slate-500"
            />
          </label>

          <label className="block space-y-1.5">
            <span className="text-xs font-medium text-slate-300">Trigger Phrases (optional)</span>
            <input
              type="text"
              value={triggersText}
              onChange={(e) => setTriggersText(e.target.value)}
              placeholder="e.g. search youtube for {{query}}"
              className="w-full px-3.5 py-2.5 rounded-xl bg-[#0a0a14] border border-white/12 focus:border-cyan-400/60 focus:outline-none text-sm text-slate-100 placeholder:text-slate-500"
            />
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-3 pt-1">
          {!training.active ? (
            <button
              type="button"
              disabled={starting}
              onClick={handleStartTraining}
              className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-gradient-to-r from-cyan-500/85 to-purple-500/85 hover:from-cyan-400 hover:to-purple-400 text-xs font-bold text-slate-950 shadow-[0_0_24px_rgba(0,212,255,0.28)] cursor-pointer disabled:opacity-50"
            >
              <CircleDot className="w-3.5 h-3.5" />
              <span>{starting ? "Starting..." : "Start Watching"}</span>
            </button>
          ) : (
            <button
              type="button"
              disabled={stopping}
              onClick={handleStopTraining}
              className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-rose-500/30 hover:bg-rose-500/45 border border-rose-400/50 text-xs font-bold text-rose-100 cursor-pointer disabled:opacity-50"
            >
              <Square className="w-3.5 h-3.5" />
              <span>{stopping ? "Saving..." : "Stop & Save Skill"}</span>
            </button>
          )}
        </div>
      </section>

      {/* Learned Playbooks Grid */}
      <section className="space-y-4">
        <h2
          className="text-sm font-bold tracking-wider text-slate-200 flex items-center gap-2"
          style={{ fontFamily: "var(--font-heading)" }}
        >
          <Bot className="w-4 h-4 text-purple-300" />
          <span>LEARNED GHOST PLAYBOOKS ({playbooks.length})</span>
        </h2>

        {playbooks.length === 0 ? (
          <div className="rounded-2xl bg-[#121220]/70 border border-white/10 p-6 text-sm text-slate-400">
            No Ghost playbooks saved yet. Teach Yui one above or say{" "}
            <span className="text-cyan-200">&ldquo;watch how I do this&rdquo;</span> in chat!
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {playbooks.map((pb) => {
              const isUserTaught = pb.source === "user_taught";
              return (
                <div
                  key={pb.id}
                  className="rounded-2xl bg-[#121220]/85 border border-white/10 hover:border-cyan-400/30 p-5 flex flex-col justify-between gap-4 transition-colors"
                >
                  <div className="space-y-3">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <h3 className="text-base font-semibold text-slate-100">{pb.name}</h3>
                        <p className="text-xs text-slate-400 mt-0.5">
                          {pb.description || pb.target_app || "Desktop automation playbook"}
                        </p>
                      </div>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <span
                          className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] border ${
                            isUserTaught
                              ? "bg-cyan-500/15 border-cyan-400/35 text-cyan-200"
                              : "bg-purple-500/15 border-purple-400/35 text-purple-200"
                          }`}
                        >
                          <Sparkles className="w-2.5 h-2.5" />
                          <span>{isUserTaught ? "User Taught" : "Auto Learned"}</span>
                        </span>
                        <span className="px-2 py-0.5 rounded-full text-[10px] bg-white/5 border border-white/10 text-slate-300">
                          {pb.success_count ?? 0} runs
                        </span>
                      </div>
                    </div>

                    {(pb.trigger_examples || []).length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {(pb.trigger_examples || []).slice(0, 4).map((tr) => (
                          <span
                            key={tr}
                            className="px-2 py-0.5 rounded-md text-[10px] bg-purple-500/12 border border-purple-400/25 text-purple-200"
                          >
                            &ldquo;{tr}&rdquo;
                          </span>
                        ))}
                      </div>
                    )}

                    <div className="flex flex-wrap items-center gap-1.5">
                      {(pb.steps || []).map((st, idx) => (
                        <div key={`${pb.id}-s-${idx}`} className="flex items-center gap-1">
                          <span className="px-2.5 py-0.5 rounded-full text-[11px] bg-white/[0.05] border border-white/10 text-slate-200">
                            {st.action === "type_into_element"
                              ? `Type ${st.text_template || "..."} → ${st.element_name || st.role_hint || "input"}`
                              : st.action === "click_element"
                              ? `Click ${st.element_name || st.role_hint || "target"}`
                              : st.action === "press_hotkey"
                              ? `Keys: ${(st.keys || []).join("+")}`
                              : st.action}
                          </span>
                          {idx < (pb.steps || []).length - 1 && (
                            <ArrowRight className="w-3 h-3 text-slate-600" />
                          )}
                        </div>
                      ))}
                    </div>
                  </div>

                  <div className="flex items-center justify-end gap-2 pt-3 border-t border-white/8">
                    {confirmDeleteId === pb.id ? (
                      <div className="inline-flex items-center gap-1">
                        <button
                          type="button"
                          onClick={() => handleDeleteConfirmed(pb.id)}
                          className="px-2.5 py-1.5 rounded-xl bg-rose-500/30 hover:bg-rose-500/45 border border-rose-400/50 text-xs font-semibold text-rose-100 cursor-pointer"
                        >
                          Confirm?
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmDeleteId(null)}
                          className="px-2 py-1.5 rounded-xl bg-white/5 hover:bg-white/10 text-xs text-slate-400 cursor-pointer"
                        >
                          Cancel
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        onClick={() => setConfirmDeleteId(pb.id)}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl bg-rose-500/10 hover:bg-rose-500/20 border border-rose-400/25 text-xs text-rose-300 cursor-pointer"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                        <span>Delete</span>
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
