import { useCallback, useEffect, useState } from "react";
import { GhostPlaybooksPanel } from "./GhostPlaybooksPanel";
import {
  ArrowLeft,
  ArrowRight,
  Brain,
  Check,
  Edit3,
  ExternalLink,
  Hand,
  Home,
  Play,
  Plus,
  Shield,
  Smartphone,
  Sparkles,
  Trash2,
  Workflow,
  X,
} from "lucide-react";

export interface RoutineStep {
  tool: string;
  args: Record<string, unknown>;
  label: string;
}

export interface RoutineConfig {
  id: string;
  title: string;
  triggers: string[];
  description: string;
  include_in_checkin: boolean;
  focus_guard: {
    enabled: boolean;
    duration_minutes: number;
    blocked_keywords?: string[];
    allowed_keywords?: string[];
  };
  steps: RoutineStep[];
  compiler_source?: string;
}

function getApiBase(): string {
  if (typeof window !== "undefined" && window.location.origin.includes(":8321")) {
    return window.location.origin;
  }
  return "http://localhost:8321";
}

const EXAMPLE_PROMPTS = [
  {
    title: "Late Night Game Dev",
    triggers: "dev mode, let's build, coding time",
    prompt: "Open VS Code, open GitHub in Brave, set volume to 45, and turn on Focus Guard for 60 mins",
    fg: true,
    checkin: true,
  },
  {
    title: "Deep Study Sprint",
    triggers: "sprint mode, exam sprint",
    prompt: "Open Student Planner in Brave, check deadlines, set volume to 30, and turn on Focus Guard for 90 mins",
    fg: true,
    checkin: true,
  },
  {
    title: "Chill Queue",
    triggers: "unwind, vibe mode",
    prompt: "Open Spotify, open YouTube in Brave, set volume to 60, and turn off Focus Guard",
    fg: false,
    checkin: false,
  },
];

/* ── Compact Quick-Run Drawer for 440px Electron Overlay ── */

interface QuickRoutinesDrawerProps {
  open: boolean;
  onClose: () => void;
  onOpenStudio: () => void;
}

export function QuickRoutinesDrawer({
  open,
  onClose,
  onOpenStudio,
}: QuickRoutinesDrawerProps) {
  const [routines, setRoutines] = useState<RoutineConfig[]>([]);
  const [runningId, setRunningId] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  const loadRoutines = useCallback(async () => {
    try {
      const res = await fetch(`${getApiBase()}/api/routines`);
      if (!res.ok) return;
      const data = await res.json();
      if (Array.isArray(data.routines)) {
        setRoutines(data.routines);
      }
    } catch {
      // Backend might be offline
    }
  }, []);

  useEffect(() => {
    if (open) {
      loadRoutines();
      setBanner(null);
    }
  }, [open, loadRoutines]);

  if (!open) return null;

  const handleRun = async (r: RoutineConfig) => {
    setRunningId(r.id);
    setBanner(null);
    try {
      const res = await fetch(`${getApiBase()}/api/routines/${encodeURIComponent(r.id)}/run`, {
        method: "POST",
      });
      if (res.ok) {
        setBanner(`Activated ${r.title}`);
      } else {
        setBanner(`Could not run ${r.title}`);
      }
    } catch {
      setBanner("Backend offline");
    } finally {
      setRunningId(null);
    }
  };

  return (
    <div className="no-drag relative z-30 border-b border-cyan-400/20 bg-[#0d0d1a]/95 backdrop-blur-2xl px-3 py-2.5 space-y-2 shadow-[0_12px_30px_rgba(0,0,0,0.45)]">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <Workflow className="w-3.5 h-3.5 text-cyan-300" />
          <span
            className="text-[11px] font-bold tracking-wider text-slate-100"
            style={{ fontFamily: "var(--font-heading)" }}
          >
            QUICK ROUTINES
          </span>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={onOpenStudio}
            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-medium bg-purple-500/20 border border-purple-400/40 text-purple-200 hover:bg-purple-500/30 transition-colors cursor-pointer"
          >
            <span>Open Studio</span>
            <ExternalLink className="w-2.5 h-2.5" />
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close quick routines drawer"
            className="p-0.5 rounded hover:bg-white/10 text-slate-400 hover:text-slate-200 cursor-pointer"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {banner && (
        <div className="px-2.5 py-1 rounded-lg bg-emerald-500/15 border border-emerald-400/30 text-[11px] text-emerald-200 flex items-center gap-1.5">
          <Check className="w-3 h-3 shrink-0" />
          <span className="truncate">{banner}</span>
        </div>
      )}

      <div className="grid grid-cols-2 gap-1.5 max-h-40 overflow-y-auto pr-0.5">
        {routines.map((r) => (
          <button
            key={r.id}
            type="button"
            disabled={runningId === r.id}
            onClick={() => handleRun(r)}
            className="group flex items-center justify-between gap-1.5 px-2.5 py-1.5 rounded-xl bg-white/[0.04] hover:bg-cyan-500/15 border border-white/10 hover:border-cyan-400/40 text-left transition-all cursor-pointer disabled:opacity-60"
          >
            <div className="min-w-0">
              <div className="text-[11px] font-medium text-slate-100 truncate">{r.title}</div>
              <div className="text-[9px] text-slate-400 truncate">
                {r.focus_guard?.enabled ? `FG ${r.focus_guard.duration_minutes || 60}m` : "Free Mode"} · {r.steps.length} steps
              </div>
            </div>
            <Play className="w-3 h-3 text-cyan-300 shrink-0 group-hover:scale-110 transition-transform" />
          </button>
        ))}
      </div>
    </div>
  );
}

/* ── Full Spacious Routines Studio Page (/routines) ──────── */

export function RoutinesStudio({
  onBackToChat,
  onOpenMemoryVault,
  onOpenRemotePairing,
}: {
  onBackToChat?: () => void;
  onOpenMemoryVault?: () => void;
  onOpenRemotePairing?: () => void;
}) {
  const [activeTab, setActiveTab] = useState<"routines" | "playbooks">("routines");
  const [routines, setRoutines] = useState<RoutineConfig[]>([]);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [title, setTitle] = useState<string>("");
  const [triggersText, setTriggersText] = useState<string>("");
  const [prompt, setPrompt] = useState<string>("");
  const [focusGuardEnabled, setFocusGuardEnabled] = useState<boolean>(true);
  const [durationMinutes, setDurationMinutes] = useState<number>(60);
  const [blockedText, setBlockedText] = useState<string>("youtube, valorant, steam, instagram, reddit");
  const [allowedText, setAllowedText] = useState<string>("mechanics, lecture, tutorial, nptel, mit, physics, math");
  const [includeInCheckin, setIncludeInCheckin] = useState<boolean>(true);

  const [previewRoutine, setPreviewRoutine] = useState<RoutineConfig | null>(null);
  const [compiling, setCompiling] = useState<boolean>(false);
  const [saving, setSaving] = useState<boolean>(false);
  const [runningId, setRunningId] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const apiBase = getApiBase();

  const fetchRoutines = useCallback(async () => {
    try {
      const res = await fetch(`${apiBase}/api/routines`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setRoutines(Array.isArray(data.routines) ? data.routines : []);
    } catch {
      setFeedback({ kind: "err", text: "Could not load saved routines from Yui backend." });
    }
  }, [apiBase]);

  useEffect(() => {
    fetchRoutines();
  }, [fetchRoutines]);

  const parseKeywordCsv = (txt: string) =>
    txt
      .split(",")
      .map((s) => s.trim().toLowerCase())
      .filter(Boolean);

  const resetForm = () => {
    setEditingId(null);
    setTitle("");
    setTriggersText("");
    setPrompt("");
    setFocusGuardEnabled(true);
    setDurationMinutes(60);
    setBlockedText("youtube, valorant, steam, instagram, reddit");
    setAllowedText("mechanics, lecture, tutorial, nptel, mit, physics, math");
    setIncludeInCheckin(true);
    setPreviewRoutine(null);
  };

  const handleCompile = async (andSave: boolean) => {
    if (!title.trim()) {
      setFeedback({ kind: "err", text: "Give your routine a clear title first." });
      return;
    }
    if (!prompt.trim() && !previewRoutine?.steps?.length) {
      setFeedback({ kind: "err", text: "Describe what Yui should do in plain English." });
      return;
    }

    setFeedback(null);
    setCompiling(true);
    if (andSave) setSaving(true);
    try {
      const body = {
        id: editingId ?? undefined,
        title: title.trim(),
        triggers: parseKeywordCsv(triggersText),
        prompt: prompt.trim(),
        focus_guard_enabled: focusGuardEnabled,
        duration_minutes: Math.max(1, Number(durationMinutes) || 60),
        blocked_keywords: parseKeywordCsv(blockedText),
        allowed_keywords: parseKeywordCsv(allowedText),
        include_in_checkin: includeInCheckin,
        save: andSave,
      };
      const res = await fetch(`${apiBase}/api/routines/compile`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const routine = data.routine as RoutineConfig;
      setPreviewRoutine(routine);
      if (andSave) {
        await fetchRoutines();
        setEditingId(routine.id);
        setFeedback({
          kind: "ok",
          text: `Saved "${routine.title}" with ${routine.steps.length} steps (${routine.compiler_source ?? "compiled"}). Yui triggers are hot-reloaded.`,
        });
      } else {
        setFeedback({
          kind: "ok",
          text: `Preview ready: compiled ${routine.steps.length} steps (${routine.compiler_source ?? "ready"}). Click Save Routine when happy.`,
        });
      }
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Compilation failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    } finally {
      setCompiling(false);
      setSaving(false);
    }
  };

  const handleSavePreviewDirect = async () => {
    if (!previewRoutine) {
      await handleCompile(true);
      return;
    }
    setSaving(true);
    setFeedback(null);
    try {
      const method = editingId ? "PUT" : "POST";
      const url = editingId
        ? `${apiBase}/api/routines/${encodeURIComponent(editingId)}`
        : `${apiBase}/api/routines`;
      const payload: RoutineConfig = {
        ...previewRoutine,
        id: editingId ?? previewRoutine.id,
        title: title.trim() || previewRoutine.title,
        triggers: parseKeywordCsv(triggersText).length
          ? parseKeywordCsv(triggersText)
          : previewRoutine.triggers,
        description: prompt.trim() || previewRoutine.description,
        include_in_checkin: includeInCheckin,
        focus_guard: {
          enabled: focusGuardEnabled,
          duration_minutes: focusGuardEnabled ? Math.max(1, Number(durationMinutes) || 60) : 0,
          blocked_keywords: parseKeywordCsv(blockedText),
          allowed_keywords: parseKeywordCsv(allowedText),
        },
      };
      const res = await fetch(url, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      await fetchRoutines();
      setFeedback({ kind: "ok", text: `Saved "${payload.title}" and hot-reloaded voice triggers.` });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Save failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    } finally {
      setSaving(false);
    }
  };

  const handleEdit = (r: RoutineConfig) => {
    setEditingId(r.id);
    setTitle(r.title);
    setTriggersText((r.triggers || []).join(", "));
    setPrompt(r.description || r.steps.map((s) => s.label).join(", "));
    setFocusGuardEnabled(Boolean(r.focus_guard?.enabled));
    setDurationMinutes(r.focus_guard?.duration_minutes || 60);
    if (r.focus_guard?.blocked_keywords?.length) {
      setBlockedText(r.focus_guard.blocked_keywords.join(", "));
    }
    if (r.focus_guard?.allowed_keywords?.length) {
      setAllowedText(r.focus_guard.allowed_keywords.join(", "));
    }
    setIncludeInCheckin(Boolean(r.include_in_checkin));
    setPreviewRoutine(r);
    setFeedback(null);
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const handleRunNow = async (r: RoutineConfig) => {
    setRunningId(r.id);
    setFeedback(null);
    try {
      const res = await fetch(`${apiBase}/api/routines/${encodeURIComponent(r.id)}/run`, {
        method: "POST",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const stepCount = data.result?.step_results?.length ?? r.steps.length;
      setFeedback({ kind: "ok", text: `Executed "${r.title}" (${stepCount} steps completed).` });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Run failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    } finally {
      setRunningId(null);
    }
  };

  const handleDeleteConfirmed = async (id: string) => {
    setFeedback(null);
    try {
      const res = await fetch(`${apiBase}/api/routines/${encodeURIComponent(id)}`, {
        method: "DELETE",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setConfirmDeleteId(null);
      if (editingId === id) resetForm();
      await fetchRoutines();
      setFeedback({ kind: "ok", text: `Deleted routine "${id}".` });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Delete failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    }
  };

  return (
    <div className="h-screen w-screen overflow-y-auto bg-[#0a0a0f] text-slate-100 selection:bg-cyan-400/25">
      <div className="max-w-6xl mx-auto px-5 py-8 space-y-8">
        {/* Header */}
        <header className="flex flex-wrap items-center justify-between gap-4 pb-5 border-b border-white/10">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-2xl bg-gradient-to-br from-cyan-400/25 to-purple-500/25 border border-cyan-400/35 flex items-center justify-center shadow-[0_0_24px_rgba(0,212,255,0.2)]">
              <Workflow className="w-5 h-5 text-cyan-300" />
            </div>
            <div>
              <h1
                className="text-xl sm:text-2xl font-bold tracking-wider text-slate-50"
                style={{ fontFamily: "var(--font-heading)" }}
              >
                YUI ROUTINES STUDIO
              </h1>
              <p className="text-xs text-slate-400">
                Describe any desktop ritual in plain English — Yui compiles and hot-reloads the voice triggers instantly.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <div className="inline-flex p-1 rounded-2xl bg-[#121220] border border-white/10">
              <button
                type="button"
                onClick={() => setActiveTab("routines")}
                className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-semibold transition-all cursor-pointer ${
                  activeTab === "routines"
                    ? "bg-gradient-to-r from-cyan-500/25 to-purple-500/25 border border-cyan-400/40 text-cyan-100"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                <Workflow className="w-3.5 h-3.5" />
                <span>Routines &amp; Focus Modes</span>
              </button>
              <button
                type="button"
                onClick={() => setActiveTab("playbooks")}
                className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-semibold transition-all cursor-pointer ${
                  activeTab === "playbooks"
                    ? "bg-gradient-to-r from-rose-500/25 to-purple-500/25 border border-rose-400/40 text-rose-100"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                <Hand className="w-3.5 h-3.5" />
                <span>Ghost Playbooks &amp; Teach Yui</span>
              </button>
            </div>

            {onOpenMemoryVault && (
              <button
                type="button"
                onClick={onOpenMemoryVault}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-cyan-500/15 hover:bg-cyan-500/25 border border-cyan-400/35 text-xs font-medium text-cyan-200 cursor-pointer"
              >
                <Brain className="w-3.5 h-3.5" />
                <span>Memory Vault</span>
              </button>
            )}

            {onOpenRemotePairing && (
              <button
                type="button"
                onClick={onOpenRemotePairing}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white/5 hover:bg-white/10 border border-white/12 text-xs font-medium text-cyan-200 cursor-pointer"
              >
                <Smartphone className="w-3.5 h-3.5" />
                <span>Remote &amp; Diagnostics</span>
              </button>
            )}

            {onBackToChat && (
              <button
                type="button"
                onClick={onBackToChat}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white/5 hover:bg-white/10 border border-white/10 text-xs text-slate-300 cursor-pointer"
              >
                <ArrowLeft className="w-3.5 h-3.5" />
                <span>Back to Chat</span>
              </button>
            )}
          </div>
        </header>

        {activeTab === "playbooks" ? (
          <GhostPlaybooksPanel apiBase={apiBase} />
        ) : (
          <>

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

        {/* Builder Card */}
        <section className="rounded-3xl bg-[#121220]/90 border border-white/10 p-6 shadow-[0_0_50px_rgba(168,85,247,0.08)] space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2
              className="text-sm font-bold tracking-wider text-cyan-200 flex items-center gap-2"
              style={{ fontFamily: "var(--font-heading)" }}
            >
              <Sparkles className="w-4 h-4 text-purple-300" />
              <span>{editingId ? `EDIT ROUTINE (${editingId})` : "CREATE NEW ROUTINE"}</span>
            </h2>
            {editingId && (
              <button
                type="button"
                onClick={resetForm}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white/5 hover:bg-white/10 border border-white/10 text-xs text-slate-300 cursor-pointer"
              >
                <Plus className="w-3.5 h-3.5" />
                <span>New Routine</span>
              </button>
            )}
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-slate-300">Title</span>
              <input
                type="text"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="e.g. Late Night Game Dev"
                className="w-full px-3.5 py-2.5 rounded-xl bg-[#0a0a14] border border-white/12 focus:border-cyan-400/60 focus:outline-none text-sm text-slate-100 placeholder:text-slate-500"
              />
            </label>

            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-slate-300">Trigger Phrases (comma-separated)</span>
              <input
                type="text"
                value={triggersText}
                onChange={(e) => setTriggersText(e.target.value)}
                placeholder="e.g. dev mode, let's build, coding time"
                className="w-full px-3.5 py-2.5 rounded-xl bg-[#0a0a14] border border-white/12 focus:border-purple-400/60 focus:outline-none text-sm text-slate-100 placeholder:text-slate-500"
              />
            </label>
          </div>

          <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-medium text-slate-300">What should Yui do?</span>
              <div className="flex flex-wrap items-center gap-1.5">
                {EXAMPLE_PROMPTS.map((ex) => (
                  <button
                    key={ex.title}
                    type="button"
                    onClick={() => {
                      setTitle(ex.title);
                      setTriggersText(ex.triggers);
                      setPrompt(ex.prompt);
                      setFocusGuardEnabled(ex.fg);
                      setIncludeInCheckin(ex.checkin);
                      setPreviewRoutine(null);
                    }}
                    className="px-2.5 py-1 rounded-full text-[11px] bg-purple-500/12 hover:bg-purple-500/22 border border-purple-400/25 text-purple-200 transition-colors cursor-pointer"
                  >
                    Try: {ex.title}
                  </button>
                ))}
              </div>
            </div>
            <textarea
              rows={3}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="Example: Open VS Code, open GitHub in Brave, set volume to 45, and turn on Focus Guard for 60 mins"
              className="w-full px-3.5 py-2.5 rounded-2xl bg-[#0a0a14] border border-white/12 focus:border-cyan-400/60 focus:outline-none text-sm text-slate-100 placeholder:text-slate-500 resize-y"
            />
          </div>

          {/* Toggles */}
          <div className="flex flex-wrap items-center gap-4 pt-1">
            <button
              type="button"
              onClick={() => setFocusGuardEnabled((v) => !v)}
              className={`inline-flex items-center gap-2 px-3.5 py-2 rounded-xl border text-xs font-medium transition-colors cursor-pointer ${
                focusGuardEnabled
                  ? "bg-amber-500/18 border-amber-400/45 text-amber-200"
                  : "bg-white/5 border-white/10 text-slate-400"
              }`}
            >
              <Shield className="w-3.5 h-3.5" />
              <span>Focus Guard: {focusGuardEnabled ? "ON" : "OFF"}</span>
            </button>

            {focusGuardEnabled && (
              <label className="inline-flex items-center gap-2 text-xs text-slate-300">
                <span>Duration (min):</span>
                <input
                  type="number"
                  min={5}
                  max={360}
                  value={durationMinutes}
                  onChange={(e) => setDurationMinutes(Number(e.target.value) || 60)}
                  className="w-20 px-2.5 py-1.5 rounded-xl bg-[#0a0a14] border border-white/12 text-xs text-slate-100"
                />
              </label>
            )}

            <button
              type="button"
              onClick={() => setIncludeInCheckin((v) => !v)}
              className={`inline-flex items-center gap-2 px-3.5 py-2 rounded-xl border text-xs font-medium transition-colors cursor-pointer ${
                includeInCheckin
                  ? "bg-cyan-500/18 border-cyan-400/45 text-cyan-200"
                  : "bg-white/5 border-white/10 text-slate-400"
              }`}
            >
              <Home className="w-3.5 h-3.5" />
              <span>Ask me when I say &ldquo;I&apos;m home&rdquo;: {includeInCheckin ? "YES" : "NO"}</span>
            </button>
          </div>

          {focusGuardEnabled && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-1">
              <label className="block space-y-1">
                <span className="text-[11px] text-slate-400">Blocked window keywords</span>
                <input
                  type="text"
                  value={blockedText}
                  onChange={(e) => setBlockedText(e.target.value)}
                  className="w-full px-3 py-1.5 rounded-xl bg-[#0a0a14] border border-white/10 text-xs text-slate-200"
                />
              </label>
              <label className="block space-y-1">
                <span className="text-[11px] text-slate-400">Allowed educational keywords</span>
                <input
                  type="text"
                  value={allowedText}
                  onChange={(e) => setAllowedText(e.target.value)}
                  className="w-full px-3 py-1.5 rounded-xl bg-[#0a0a14] border border-white/10 text-xs text-slate-200"
                />
              </label>
            </div>
          )}

          {/* Action Row */}
          <div className="flex flex-wrap items-center gap-3 pt-2">
            <button
              type="button"
              disabled={compiling}
              onClick={() => handleCompile(false)}
              className="px-4 py-2 rounded-xl bg-white/8 hover:bg-white/15 border border-white/15 text-xs font-semibold text-slate-100 transition-colors cursor-pointer disabled:opacity-50"
            >
              {compiling && !saving ? "Compiling..." : "Preview Steps"}
            </button>
            <button
              type="button"
              disabled={compiling || saving}
              onClick={() => (previewRoutine ? handleSavePreviewDirect() : handleCompile(true))}
              className="inline-flex items-center gap-2 px-5 py-2 rounded-xl bg-gradient-to-r from-cyan-500/80 to-purple-500/80 hover:from-cyan-400 hover:to-purple-400 text-xs font-bold text-slate-950 shadow-[0_0_24px_rgba(0,212,255,0.28)] transition-all cursor-pointer disabled:opacity-50"
            >
              <Check className="w-3.5 h-3.5" />
              <span>{saving ? "Saving..." : previewRoutine ? "Save Routine" : "Preview Steps & Save"}</span>
            </button>
          </div>

          {/* Compiled Step Pills Preview */}
          {previewRoutine && (
            <div className="p-4 rounded-2xl bg-[#0a0a14]/90 border border-cyan-400/25 space-y-2.5">
              <div className="flex items-center justify-between text-xs">
                <span className="font-semibold text-cyan-200">Compiled Command Chain</span>
                <span className="text-[11px] text-slate-400">
                  Engine: {previewRoutine.compiler_source ?? "custom"} · {previewRoutine.steps.length} steps
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {previewRoutine.steps.map((step, idx) => (
                  <div key={`${step.tool}-${idx}`} className="flex items-center gap-2">
                    <span className="px-3 py-1 rounded-full text-xs bg-cyan-500/12 border border-cyan-400/35 text-cyan-100">
                      {step.label}
                    </span>
                    {idx < previewRoutine.steps.length - 1 && (
                      <ArrowRight className="w-3.5 h-3.5 text-slate-500" />
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>

        {/* Saved Routines Grid */}
        <section className="space-y-4 pb-8">
          <div className="flex items-center justify-between">
            <h2
              className="text-sm font-bold tracking-wider text-slate-200"
              style={{ fontFamily: "var(--font-heading)" }}
            >
              SAVED ROUTINES ({routines.length})
            </h2>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {routines.map((r) => (
              <div
                key={r.id}
                className="rounded-2xl bg-[#121220]/85 border border-white/10 hover:border-cyan-400/30 p-5 flex flex-col justify-between gap-4 transition-colors"
              >
                <div className="space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <h3 className="text-base font-semibold text-slate-100">{r.title}</h3>
                      <p className="text-xs text-slate-400 mt-0.5">{r.description || "Custom desktop routine"}</p>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      {r.include_in_checkin && (
                        <span className="px-2 py-0.5 rounded-full text-[10px] bg-cyan-500/15 border border-cyan-400/30 text-cyan-200">
                          I&apos;m Home
                        </span>
                      )}
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] border ${
                          r.focus_guard?.enabled
                            ? "bg-amber-500/18 border-amber-400/40 text-amber-200"
                            : "bg-white/5 border-white/10 text-slate-400"
                        }`}
                      >
                        {r.focus_guard?.enabled ? `FG ${r.focus_guard.duration_minutes || 60}m` : "FG OFF"}
                      </span>
                    </div>
                  </div>

                  {/* Triggers */}
                  <div className="flex flex-wrap gap-1.5">
                    {(r.triggers || []).slice(0, 6).map((tr) => (
                      <span
                        key={tr}
                        className="px-2 py-0.5 rounded-md text-[10px] bg-purple-500/12 border border-purple-400/25 text-purple-200"
                      >
                        &ldquo;{tr}&rdquo;
                      </span>
                    ))}
                  </div>

                  {/* Step pills */}
                  <div className="flex flex-wrap items-center gap-1.5">
                    {r.steps.map((st, idx) => (
                      <div key={`${r.id}-st-${idx}`} className="flex items-center gap-1">
                        <span className="px-2.5 py-0.5 rounded-full text-[11px] bg-white/[0.05] border border-white/10 text-slate-200">
                          {st.label}
                        </span>
                        {idx < r.steps.length - 1 && (
                          <ArrowRight className="w-3 h-3 text-slate-600" />
                        )}
                      </div>
                    ))}
                  </div>
                </div>

                {/* Card Footer Actions */}
                <div className="flex items-center justify-between gap-2 pt-3 border-t border-white/8">
                  <button
                    type="button"
                    disabled={runningId === r.id}
                    onClick={() => handleRunNow(r)}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-emerald-500/18 hover:bg-emerald-500/28 border border-emerald-400/35 text-xs font-medium text-emerald-200 cursor-pointer disabled:opacity-50"
                  >
                    <Play className="w-3.5 h-3.5" />
                    <span>{runningId === r.id ? "Running..." : "Run Now"}</span>
                  </button>

                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => handleEdit(r)}
                      className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-white/5 hover:bg-white/10 border border-white/10 text-xs text-slate-200 cursor-pointer"
                    >
                      <Edit3 className="w-3.5 h-3.5" />
                      <span>Edit</span>
                    </button>

                    {confirmDeleteId === r.id ? (
                      <div className="inline-flex items-center gap-1">
                        <button
                          type="button"
                          onClick={() => handleDeleteConfirmed(r.id)}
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
                        onClick={() => setConfirmDeleteId(r.id)}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl bg-rose-500/10 hover:bg-rose-500/20 border border-rose-400/25 text-xs text-rose-300 cursor-pointer"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                        <span>Delete</span>
                      </button>
                    )}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </section>
          </>
        )}
      </div>
    </div>
  );
}
