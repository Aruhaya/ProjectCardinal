import { useCallback, useEffect, useState, type DragEvent } from "react";
import {
  Archive,
  ArrowLeft,
  BookOpen,
  Brain,
  Check,
  Database,
  Edit3,
  FileUp,
  History,
  Pin,
  Plus,
  Search,
  Smartphone,
  Sparkles,
  Star,
  Trash2,
  Upload,
  Workflow,
  X,
} from "lucide-react";

interface MemoryItem {
  id: string;
  text: string;
  category: string;
  source: string;
  pinned: boolean;
  created_at: string;
  updated_at: string;
  confidence: number;
}

interface BackupMeta {
  filename: string;
  path: string;
  modified_at?: string;
}

interface SessionSummary {
  session_id: string;
  started_at: string;
  ended_at: string;
  turn_count: number;
  summary: string;
  open_threads: string;
  last_topics: string;
}

interface ExtractedPreviewFact {
  fact: string;
  category: string;
  pinned_suggested: boolean;
  selected: boolean;
}

interface TransplantJob {
  job_id: string;
  filename: string;
  mode: string;
  dry_run: boolean;
  status: "queued" | "running" | "preview_ready" | "completed" | "failed";
  chunks_done: number;
  chunks_total: number;
  facts_extracted: number;
  added: number;
  updated: number;
  skipped_duplicates: number;
  errors: string[];
  backup?: BackupMeta | null;
  extracted_facts: ExtractedPreviewFact[];
}

const CATEGORIES = [
  "all",
  "identity",
  "project",
  "academic",
  "preference",
  "relationship",
  "schedule",
  "general",
] as const;

const EDITABLE_CATEGORIES = CATEGORIES.filter((c) => c !== "all");

const CATEGORY_BADGE_STYLES: Record<string, string> = {
  identity: "bg-cyan-500/15 border-cyan-400/35 text-cyan-200",
  project: "bg-purple-500/15 border-purple-400/35 text-purple-200",
  academic: "bg-amber-500/15 border-amber-400/35 text-amber-200",
  preference: "bg-pink-500/15 border-pink-400/35 text-pink-200",
  relationship: "bg-rose-500/15 border-rose-400/35 text-rose-200",
  schedule: "bg-emerald-500/15 border-emerald-400/35 text-emerald-200",
  general: "bg-slate-500/15 border-slate-400/35 text-slate-200",
};

function getApiBase(): string {
  if (typeof window !== "undefined" && window.location.origin.includes(":8321")) {
    return window.location.origin;
  }
  return "http://localhost:8321";
}

interface MemoryVaultProps {
  onBackToChat?: () => void;
  onOpenRoutinesStudio?: () => void;
  onOpenRemotePairing?: () => void;
}

export function MemoryVault({ onBackToChat, onOpenRoutinesStudio, onOpenRemotePairing }: MemoryVaultProps) {
  const apiBase = getApiBase();
  const [activeTab, setActiveTab] = useState<"facts" | "transplant" | "continuity">("facts");
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  // Tab 1: Facts state
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [totalAll, setTotalAll] = useState<number>(0);
  const [pinnedCount, setPinnedCount] = useState<number>(0);
  const [byCategory, setByCategory] = useState<Record<string, number>>({});
  const [lastBackup, setLastBackup] = useState<BackupMeta | null>(null);
  const [searchText, setSearchText] = useState<string>("");
  const [selectedCat, setSelectedCat] = useState<string>("all");
  const [pinnedOnly, setPinnedOnly] = useState<boolean>(false);
  const [loadingFacts, setLoadingFacts] = useState<boolean>(false);

  const [showAddForm, setShowAddForm] = useState<boolean>(false);
  const [newFactText, setNewFactText] = useState<string>("");
  const [newFactCat, setNewFactCat] = useState<string>("general");
  const [newFactPinned, setNewFactPinned] = useState<boolean>(false);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [editText, setEditText] = useState<string>("");
  const [editCat, setEditCat] = useState<string>("general");
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  // Tab 2: Transplant state
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [pastedText, setPastedText] = useState<string>("");
  const [transplantMode, setTransplantMode] = useState<"local" | "cloud">("local");
  const [dryRun, setDryRun] = useState<boolean>(true);
  const [dragOver, setDragOver] = useState<boolean>(false);
  const [activeJob, setActiveJob] = useState<TransplantJob | null>(null);
  const [selectedIndices, setSelectedIndices] = useState<Set<number>>(new Set());
  const [pinIndices, setPinIndices] = useState<Set<number>>(new Set());
  const [committing, setCommitting] = useState<boolean>(false);

  // Tab 3: Continuity & Diary state
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [confirmDeleteSessionId, setConfirmDeleteSessionId] = useState<string | null>(null);
  const [diaryPath, setDiaryPath] = useState<string>("");
  const [diaryContent, setDiaryContent] = useState<string>("");
  const [savingDiary, setSavingDiary] = useState<boolean>(false);

  const fetchMemories = useCallback(async () => {
    setLoadingFacts(true);
    try {
      const qs = new URLSearchParams();
      if (selectedCat !== "all") qs.set("category", selectedCat);
      if (searchText.trim()) qs.set("search", searchText.trim());
      if (pinnedOnly) qs.set("pinned_only", "true");
      qs.set("limit", "200");

      const res = await fetch(`${apiBase}/api/memory?${qs.toString()}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setMemories(Array.isArray(data.items) ? data.items : []);
      setTotalAll(Number(data.total_all ?? 0));
      setPinnedCount(Number(data.pinned_count ?? 0));
      setByCategory(data.by_category || data.categories || {});
      setLastBackup(data.last_backup || null);
    } catch {
      setFeedback({ kind: "err", text: "Could not load Memory Vault records from backend." });
    } finally {
      setLoadingFacts(false);
    }
  }, [apiBase, selectedCat, searchText, pinnedOnly]);

  const fetchContinuityAndDiary = useCallback(async () => {
    try {
      const [sRes, dRes] = await Promise.all([
        fetch(`${apiBase}/api/memory/sessions`),
        fetch(`${apiBase}/api/memory/diary`),
      ]);
      if (sRes.ok) {
        const sData = await sRes.json();
        setSessions(Array.isArray(sData.sessions) ? sData.sessions : []);
      }
      if (dRes.ok) {
        const dData = await dRes.json();
        setDiaryPath(String(dData.path || ""));
        setDiaryContent(String(dData.content || ""));
      }
    } catch {
      setFeedback({ kind: "err", text: "Could not load session summaries or diary." });
    }
  }, [apiBase]);

  useEffect(() => {
    fetchMemories();
  }, [fetchMemories]);

  useEffect(() => {
    if (activeTab === "continuity") {
      fetchContinuityAndDiary();
    }
  }, [activeTab, fetchContinuityAndDiary]);

  // Poll live transplant job while queued/running
  useEffect(() => {
    if (!activeJob || (activeJob.status !== "queued" && activeJob.status !== "running")) {
      return;
    }
    const timer = window.setInterval(async () => {
      try {
        const res = await fetch(`${apiBase}/api/memory/transplant/${encodeURIComponent(activeJob.job_id)}`);
        if (!res.ok) return;
        const data = await res.json();
        const job = data.job as TransplantJob;
        setActiveJob(job);
        if (job.status === "preview_ready") {
          const allIdx = new Set<number>();
          const pIdx = new Set<number>();
          (job.extracted_facts || []).forEach((f, idx) => {
            allIdx.add(idx);
            if (f.pinned_suggested) pIdx.add(idx);
          });
          setSelectedIndices(allIdx);
          setPinIndices(pIdx);
          setFeedback({
            kind: "ok",
            text: `Preview ready: extracted ${job.facts_extracted} durable facts from ${job.filename}. Review & commit below.`,
          });
        } else if (job.status === "completed") {
          await fetchMemories();
          setFeedback({
            kind: "ok",
            text: `Transplant finished: +${job.added} added, ${job.updated} updated, ${job.skipped_duplicates} duplicates skipped.`,
          });
        } else if (job.status === "failed") {
          setFeedback({
            kind: "err",
            text: `Transplant failed: ${(job.errors || []).join("; ") || "Unknown error"}`,
          });
        }
      } catch {
        // Ignore transient poll error
      }
    }, 800);
    return () => window.clearInterval(timer);
  }, [activeJob, apiBase, fetchMemories]);

  const handleBackupVault = async () => {
    setFeedback(null);
    try {
      const res = await fetch(`${apiBase}/api/memory/backup`, { method: "POST" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setLastBackup({ filename: data.filename, path: data.path, modified_at: data.exported_at });
      setFeedback({
        kind: "ok",
        text: `Backed up ${data.count ?? 0} memories to ${data.filename}.`,
      });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Backup failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    }
  };

  const handleAddMemory = async () => {
    if (!newFactText.trim()) {
      setFeedback({ kind: "err", text: "Enter memory text first." });
      return;
    }
    setFeedback(null);
    try {
      const res = await fetch(`${apiBase}/api/memory`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text: newFactText.trim(),
          category: newFactCat,
          pinned: newFactPinned,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setNewFactText("");
      setNewFactPinned(false);
      setShowAddForm(false);
      await fetchMemories();
      const actionMsg =
        data.action === "updated"
          ? "Updated existing memory cleanly (supersede hygiene)."
          : data.action === "skipped_duplicate"
          ? "Already stored — refreshed timestamp cleanly."
          : "Added memory to Vault.";
      setFeedback({ kind: "ok", text: actionMsg });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Failed adding memory: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    }
  };

  const handleTogglePin = async (item: MemoryItem) => {
    try {
      const res = await fetch(`${apiBase}/api/memory/${encodeURIComponent(item.id)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pinned: !item.pinned }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      await fetchMemories();
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Pin update failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    }
  };

  const handleSaveEdit = async (memoryId: string) => {
    if (!editText.trim()) return;
    try {
      const res = await fetch(`${apiBase}/api/memory/${encodeURIComponent(memoryId)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: editText.trim(), category: editCat }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setEditingId(null);
      await fetchMemories();
      setFeedback({ kind: "ok", text: "Memory updated and re-embedded." });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Edit failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    }
  };

  const handleDeleteConfirmed = async (memoryId: string) => {
    try {
      const res = await fetch(`${apiBase}/api/memory/${encodeURIComponent(memoryId)}`, {
        method: "DELETE",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setConfirmDeleteId(null);
      await fetchMemories();
      setFeedback({ kind: "ok", text: "Memory deleted from Vault." });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Delete failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    }
  };

  const handleDropFile = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragOver(false);
    const f = e.dataTransfer?.files?.[0];
    if (f) {
      setSelectedFile(f);
    }
  };

  const handleStartTransplant = async () => {
    if (!selectedFile && !pastedText.trim()) {
      setFeedback({ kind: "err", text: "Drop a file (.json/.xml/.html/.txt/.md) or paste text first." });
      return;
    }
    setFeedback(null);
    try {
      let res: Response;
      if (selectedFile) {
        const fd = new FormData();
        fd.append("file", selectedFile);
        fd.append("mode", transplantMode);
        fd.append("dry_run", dryRun ? "true" : "false");
        res = await fetch(`${apiBase}/api/memory/transplant`, {
          method: "POST",
          body: fd,
        });
      } else {
        res = await fetch(`${apiBase}/api/memory/transplant`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            text: pastedText.trim(),
            filename: "pasted_notes.txt",
            mode: transplantMode,
            dry_run: dryRun,
          }),
        });
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setActiveJob(data.job as TransplantJob);
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Transplant failed to start: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    }
  };

  const handleCommitPreview = async () => {
    if (!activeJob) return;
    setCommitting(true);
    setFeedback(null);
    try {
      const res = await fetch(
        `${apiBase}/api/memory/transplant/${encodeURIComponent(activeJob.job_id)}/commit`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            selected_indices: Array.from(selectedIndices),
            pin_indices: Array.from(pinIndices),
          }),
        }
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const doneJob = data.job as TransplantJob;
      setActiveJob(doneJob);
      await fetchMemories();
      setFeedback({
        kind: "ok",
        text: `Committed to Vault (pre-import backup saved): +${doneJob.added} added, ${doneJob.updated} updated, ${doneJob.skipped_duplicates} duplicates skipped.`,
      });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Commit failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    } finally {
      setCommitting(false);
    }
  };

  const handleDeleteSessionConfirmed = async (sessionId: string) => {
    try {
      const res = await fetch(`${apiBase}/api/memory/sessions/${encodeURIComponent(sessionId)}`, {
        method: "DELETE",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setConfirmDeleteSessionId(null);
      await fetchContinuityAndDiary();
      setFeedback({ kind: "ok", text: `Pruned session summary '${sessionId}'.` });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Could not prune session: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    }
  };

  const handleSaveDiary = async () => {
    setSavingDiary(true);
    setFeedback(null);
    try {
      const res = await fetch(`${apiBase}/api/memory/diary`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: diaryContent }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setFeedback({
        kind: "ok",
        text: data.backup_file
          ? `Saved yuidiary.txt safely (auto-backup created before write).`
          : `Saved yuidiary.txt safely.`,
      });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Save diary failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    } finally {
      setSavingDiary(false);
    }
  };

  const progressPct =
    activeJob && activeJob.chunks_total > 0
      ? Math.round((activeJob.chunks_done / activeJob.chunks_total) * 100)
      : 0;

  return (
    <div className="h-screen w-screen overflow-y-auto bg-[#0b0d17] text-slate-100 selection:bg-cyan-400/25">
      <div className="max-w-6xl mx-auto px-5 py-7 space-y-6">
        {/* Header */}
        <header className="flex flex-wrap items-center justify-between gap-4 pb-5 border-b border-white/10">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-2xl bg-gradient-to-br from-cyan-400/25 to-purple-500/25 border border-cyan-400/35 flex items-center justify-center shadow-[0_0_24px_rgba(34,211,238,0.2)]">
              <Brain className="w-5 h-5 text-cyan-300" />
            </div>
            <div>
              <h1
                className="text-xl sm:text-2xl font-bold tracking-wider text-slate-50"
                style={{ fontFamily: "var(--font-heading)" }}
              >
                YUI MEMORY VAULT
              </h1>
              <p className="text-xs text-slate-400">
                {totalAll} memories · {pinnedCount} pinned ·{" "}
                {lastBackup ? `Last backup: ${lastBackup.filename}` : "No backups yet"}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={handleBackupVault}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-emerald-500/15 hover:bg-emerald-500/25 border border-emerald-400/35 text-xs font-medium text-emerald-200 cursor-pointer"
            >
              <Archive className="w-3.5 h-3.5" />
              <span>Backup Vault</span>
            </button>

            {onOpenRoutinesStudio && (
              <button
                type="button"
                onClick={onOpenRoutinesStudio}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-purple-500/15 hover:bg-purple-500/25 border border-purple-400/35 text-xs font-medium text-purple-200 cursor-pointer"
              >
                <Workflow className="w-3.5 h-3.5" />
                <span>Routines Studio</span>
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

        {/* Sub-Nav Tabs */}
        <div className="inline-flex flex-wrap p-1 rounded-2xl bg-[#121526] border border-white/10 gap-1">
          <button
            type="button"
            onClick={() => setActiveTab("facts")}
            className={`inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-semibold transition-all cursor-pointer ${
              activeTab === "facts"
                ? "bg-gradient-to-r from-cyan-500/25 to-purple-500/25 border border-cyan-400/40 text-cyan-100"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Database className="w-3.5 h-3.5" />
            <span>Long-Term Facts</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("transplant")}
            className={`inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-semibold transition-all cursor-pointer ${
              activeTab === "transplant"
                ? "bg-gradient-to-r from-purple-500/25 to-pink-500/25 border border-purple-400/40 text-purple-100"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Upload className="w-3.5 h-3.5" />
            <span>Memory Transplant</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("continuity")}
            className={`inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-semibold transition-all cursor-pointer ${
              activeTab === "continuity"
                ? "bg-gradient-to-r from-amber-500/20 to-rose-500/20 border border-amber-400/40 text-amber-100"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <History className="w-3.5 h-3.5" />
            <span>Session Continuity &amp; Diary</span>
          </button>
        </div>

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

        {/* TAB 1: LONG-TERM FACTS */}
        {activeTab === "facts" && (
          <div className="space-y-5 pb-10">
            <div className="rounded-2xl bg-[#121526]/90 border border-white/10 p-4 space-y-4">
              <div className="flex flex-wrap items-center gap-3">
                <div className="relative flex-1 min-w-[220px]">
                  <Search className="w-4 h-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
                  <input
                    type="text"
                    value={searchText}
                    onChange={(e) => setSearchText(e.target.value)}
                    placeholder="Search stored memories..."
                    className="w-full pl-10 pr-4 py-2 rounded-xl bg-[#0b0d17] border border-white/12 focus:border-cyan-400/60 focus:outline-none text-sm text-slate-100 placeholder:text-slate-500"
                  />
                </div>

                <button
                  type="button"
                  onClick={() => setPinnedOnly((v) => !v)}
                  className={`inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border text-xs font-medium cursor-pointer ${
                    pinnedOnly
                      ? "bg-amber-500/20 border-amber-400/45 text-amber-200"
                      : "bg-white/5 border-white/10 text-slate-300 hover:bg-white/10"
                  }`}
                >
                  <Star className={`w-3.5 h-3.5 ${pinnedOnly ? "fill-amber-300 text-amber-300" : ""}`} />
                  <span>Pinned Only ({pinnedCount})</span>
                </button>

                <button
                  type="button"
                  onClick={() => setShowAddForm((v) => !v)}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-gradient-to-r from-cyan-500/80 to-purple-500/80 hover:from-cyan-400 hover:to-purple-400 text-xs font-bold text-slate-950 cursor-pointer"
                >
                  <Plus className="w-3.5 h-3.5" />
                  <span>Add Memory</span>
                </button>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {CATEGORIES.map((cat) => {
                  const count = cat === "all" ? totalAll : (byCategory[cat] ?? 0);
                  const active = selectedCat === cat;
                  return (
                    <button
                      key={cat}
                      type="button"
                      onClick={() => setSelectedCat(cat)}
                      className={`px-3 py-1 rounded-full text-[11px] font-medium border transition-colors cursor-pointer ${
                        active
                          ? "bg-cyan-500/22 border-cyan-400/50 text-cyan-100"
                          : "bg-[#0b0d17]/70 border-white/10 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      {cat.charAt(0).toUpperCase() + cat.slice(1)} ({count})
                    </button>
                  );
                })}
              </div>

              {showAddForm && (
                <div className="p-4 rounded-2xl bg-[#0b0d17] border border-cyan-400/30 space-y-3">
                  <textarea
                    rows={2}
                    value={newFactText}
                    onChange={(e) => setNewFactText(e.target.value)}
                    placeholder="Enter a concise durable fact (e.g., Mechanics MSE-2 is scheduled for Nov 14)..."
                    className="w-full px-3 py-2 rounded-xl bg-[#121526] border border-white/12 focus:border-cyan-400/60 focus:outline-none text-sm text-slate-100 placeholder:text-slate-500"
                  />
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex flex-wrap items-center gap-3">
                      <select
                        value={newFactCat}
                        onChange={(e) => setNewFactCat(e.target.value)}
                        className="px-3 py-1.5 rounded-xl bg-[#121526] border border-white/12 text-xs text-slate-100"
                      >
                        {EDITABLE_CATEGORIES.map((c) => (
                          <option key={c} value={c}>
                            {c}
                          </option>
                        ))}
                      </select>

                      <button
                        type="button"
                        onClick={() => setNewFactPinned((v) => !v)}
                        className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border text-xs cursor-pointer ${
                          newFactPinned
                            ? "bg-amber-500/20 border-amber-400/45 text-amber-200"
                            : "bg-white/5 border-white/10 text-slate-400"
                        }`}
                      >
                        <Pin className="w-3.5 h-3.5" />
                        <span>{newFactPinned ? "Pinned Core Fact" : "Pin to Core"}</span>
                      </button>
                    </div>

                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => setShowAddForm(false)}
                        className="px-3 py-1.5 rounded-xl bg-white/5 hover:bg-white/10 text-xs text-slate-400 cursor-pointer"
                      >
                        Cancel
                      </button>
                      <button
                        type="button"
                        onClick={handleAddMemory}
                        className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-xl bg-cyan-500/25 hover:bg-cyan-500/35 border border-cyan-400/45 text-xs font-semibold text-cyan-100 cursor-pointer"
                      >
                        <Check className="w-3.5 h-3.5" />
                        <span>Save Fact</span>
                      </button>
                    </div>
                  </div>
                </div>
              )}
            </div>

            {loadingFacts && memories.length === 0 ? (
              <div className="rounded-2xl bg-[#121526]/70 border border-white/10 p-6 text-sm text-slate-400">
                Loading memories...
              </div>
            ) : memories.length === 0 ? (
              <div className="rounded-2xl bg-[#121526]/70 border border-white/10 p-6 text-sm text-slate-400">
                No matching memories found in Vault. Add one manually or import chat history via Memory Transplant.
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {memories.map((item) => (
                  <div
                    key={item.id}
                    className={`rounded-2xl bg-[#121526]/85 border p-4 flex flex-col justify-between gap-3 transition-colors ${
                      item.pinned
                        ? "border-amber-400/35 shadow-[0_0_24px_rgba(251,191,36,0.06)]"
                        : "border-white/10 hover:border-cyan-400/25"
                    }`}
                  >
                    <div className="space-y-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] font-medium border ${
                              CATEGORY_BADGE_STYLES[item.category] || CATEGORY_BADGE_STYLES.general
                            }`}
                          >
                            {item.category}
                          </span>
                          <span className="px-2 py-0.5 rounded-full text-[10px] bg-white/5 border border-white/10 text-slate-400">
                            {item.source}
                          </span>
                        </div>

                        <button
                          type="button"
                          onClick={() => handleTogglePin(item)}
                          title={item.pinned ? "Unpin memory" : "Pin memory"}
                          aria-label={item.pinned ? "Unpin memory" : "Pin memory"}
                          className={`p-1.5 rounded-lg border transition-colors cursor-pointer ${
                            item.pinned
                              ? "bg-amber-500/20 border-amber-400/45 text-amber-300"
                              : "bg-white/5 border-white/10 text-slate-400 hover:text-amber-200"
                          }`}
                        >
                          <Star className={`w-3.5 h-3.5 ${item.pinned ? "fill-amber-300" : ""}`} />
                        </button>
                      </div>

                      {editingId === item.id ? (
                        <div className="space-y-2">
                          <textarea
                            rows={2}
                            value={editText}
                            onChange={(e) => setEditText(e.target.value)}
                            className="w-full px-3 py-2 rounded-xl bg-[#0b0d17] border border-cyan-400/45 text-sm text-slate-100"
                          />
                          <div className="flex items-center justify-between gap-2">
                            <select
                              value={editCat}
                              onChange={(e) => setEditCat(e.target.value)}
                              className="px-2.5 py-1 rounded-lg bg-[#0b0d17] border border-white/12 text-xs text-slate-100"
                            >
                              {EDITABLE_CATEGORIES.map((c) => (
                                <option key={c} value={c}>
                                  {c}
                                </option>
                              ))}
                            </select>
                            <div className="flex items-center gap-1.5">
                              <button
                                type="button"
                                onClick={() => setEditingId(null)}
                                className="px-2.5 py-1 rounded-lg bg-white/5 text-xs text-slate-400 cursor-pointer"
                              >
                                Cancel
                              </button>
                              <button
                                type="button"
                                onClick={() => handleSaveEdit(item.id)}
                                className="px-3 py-1 rounded-lg bg-cyan-500/25 border border-cyan-400/45 text-xs font-semibold text-cyan-100 cursor-pointer"
                              >
                                Save
                              </button>
                            </div>
                          </div>
                        </div>
                      ) : (
                        <p className="text-sm text-slate-100 leading-relaxed">{item.text}</p>
                      )}
                    </div>

                    <div className="flex items-center justify-between gap-2 pt-2 border-t border-white/8 text-[11px] text-slate-500">
                      <span>{item.updated_at ? new Date(item.updated_at).toLocaleDateString() : ""}</span>
                      <div className="flex items-center gap-1.5">
                        {editingId !== item.id && (
                          <button
                            type="button"
                            onClick={() => {
                              setEditingId(item.id);
                              setEditText(item.text);
                              setEditCat(item.category);
                            }}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white/5 hover:bg-white/10 text-xs text-slate-300 cursor-pointer"
                          >
                            <Edit3 className="w-3 h-3" />
                            <span>Edit</span>
                          </button>
                        )}
                        {confirmDeleteId === item.id ? (
                          <div className="inline-flex items-center gap-1">
                            <button
                              type="button"
                              onClick={() => handleDeleteConfirmed(item.id)}
                              className="px-2.5 py-1 rounded-lg bg-rose-500/30 border border-rose-400/50 text-xs font-semibold text-rose-100 cursor-pointer"
                            >
                              Confirm?
                            </button>
                            <button
                              type="button"
                              onClick={() => setConfirmDeleteId(null)}
                              className="px-2 py-1 rounded-lg bg-white/5 text-xs text-slate-400 cursor-pointer"
                            >
                              Cancel
                            </button>
                          </div>
                        ) : (
                          <button
                            type="button"
                            onClick={() => setConfirmDeleteId(item.id)}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-rose-500/10 hover:bg-rose-500/20 border border-rose-400/25 text-xs text-rose-300 cursor-pointer"
                          >
                            <Trash2 className="w-3 h-3" />
                            <span>Delete</span>
                          </button>
                        )}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* TAB 2: MEMORY TRANSPLANT */}
        {activeTab === "transplant" && (
          <div className="space-y-6 pb-10">
            <section className="rounded-3xl bg-[#121526]/90 border border-white/10 p-6 space-y-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2
                    className="text-sm font-bold tracking-wider text-purple-200 flex items-center gap-2"
                    style={{ fontFamily: "var(--font-heading)" }}
                  >
                    <Sparkles className="w-4 h-4 text-cyan-300" />
                    <span>BULK MEMORY TRANSPLANT</span>
                  </h2>
                  <p className="text-xs text-slate-400 mt-1">
                    Import exported Gemini, ChatGPT, XML, HTML Takeout, Markdown, or text archives with automatic pre-import backup and deduplication.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={handleBackupVault}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white/5 hover:bg-white/10 border border-white/12 text-xs text-slate-200 cursor-pointer"
                >
                  <Archive className="w-3.5 h-3.5 text-emerald-300" />
                  <span>Backup Vault</span>
                </button>
              </div>

              {/* Dropzone */}
              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setDragOver(true);
                }}
                onDragLeave={() => setDragOver(false)}
                onDrop={handleDropFile}
                className={`rounded-2xl border-2 border-dashed p-6 text-center transition-colors ${
                  dragOver
                    ? "border-cyan-400 bg-cyan-500/10"
                    : "border-white/15 bg-[#0b0d17]/80 hover:border-purple-400/45"
                }`}
              >
                <FileUp className="w-7 h-7 text-cyan-300 mx-auto mb-2" />
                <p className="text-sm text-slate-200 font-medium">
                  {selectedFile
                    ? `Selected: ${selectedFile.name} (${(selectedFile.size / 1024).toFixed(1)} KB)`
                    : "Drag & drop .json, .xml, .html, .txt, or .md chat export here"}
                </p>
                <div className="mt-3 flex items-center justify-center gap-2">
                  <label className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-purple-500/20 hover:bg-purple-500/30 border border-purple-400/35 text-xs font-medium text-purple-100 cursor-pointer">
                    <span>Choose File</span>
                    <input
                      type="file"
                      accept=".json,.xml,.html,.htm,.txt,.md"
                      onChange={(e) => setSelectedFile(e.target.files?.[0] || null)}
                      className="hidden"
                    />
                  </label>
                  {selectedFile && (
                    <button
                      type="button"
                      onClick={() => setSelectedFile(null)}
                      className="px-3 py-1.5 rounded-xl bg-white/5 text-xs text-slate-400 cursor-pointer"
                    >
                      Clear File
                    </button>
                  )}
                </div>
              </div>

              <div className="space-y-1.5">
                <span className="text-xs font-medium text-slate-300">Or paste exported chat text / notes directly</span>
                <textarea
                  rows={4}
                  value={pastedText}
                  onChange={(e) => setPastedText(e.target.value)}
                  placeholder="Paste conversation turns or notes here..."
                  className="w-full px-3.5 py-2.5 rounded-2xl bg-[#0b0d17] border border-white/12 focus:border-cyan-400/60 focus:outline-none text-sm text-slate-100 placeholder:text-slate-500"
                />
              </div>

              <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setTransplantMode("local")}
                    className={`px-3.5 py-2 rounded-xl border text-xs font-medium cursor-pointer ${
                      transplantMode === "local"
                        ? "bg-cyan-500/20 border-cyan-400/45 text-cyan-100"
                        : "bg-white/5 border-white/10 text-slate-400"
                    }`}
                  >
                    Local Ollama (Private/Free)
                  </button>
                  <button
                    type="button"
                    onClick={() => setTransplantMode("cloud")}
                    className={`px-3.5 py-2 rounded-xl border text-xs font-medium cursor-pointer ${
                      transplantMode === "cloud"
                        ? "bg-purple-500/20 border-purple-400/45 text-purple-100"
                        : "bg-white/5 border-white/10 text-slate-400"
                    }`}
                  >
                    Cloud Gemini Lite (Paced)
                  </button>
                  <button
                    type="button"
                    onClick={() => setDryRun((v) => !v)}
                    className={`px-3.5 py-2 rounded-xl border text-xs font-medium cursor-pointer ${
                      dryRun
                        ? "bg-amber-500/18 border-amber-400/45 text-amber-200"
                        : "bg-white/5 border-white/10 text-slate-400"
                    }`}
                  >
                    Preview Before Saving (Dry Run): {dryRun ? "ON" : "OFF"}
                  </button>
                </div>

                <button
                  type="button"
                  disabled={activeJob?.status === "running" || activeJob?.status === "queued"}
                  onClick={handleStartTransplant}
                  className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-gradient-to-r from-cyan-500/85 to-purple-500/85 hover:from-cyan-400 hover:to-purple-400 text-xs font-bold text-slate-950 cursor-pointer disabled:opacity-50"
                >
                  <Upload className="w-3.5 h-3.5" />
                  <span>{dryRun ? "Extract & Preview" : "Run Transplant"}</span>
                </button>
              </div>

              {activeJob && (
                <div className="p-4 rounded-2xl bg-[#0b0d17] border border-white/12 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="font-semibold text-cyan-200">
                      Job {activeJob.job_id} · Status: {activeJob.status.toUpperCase()}
                    </span>
                    <span className="text-slate-400">
                      Chunks {activeJob.chunks_done}/{activeJob.chunks_total} · Extracted {activeJob.facts_extracted} · Added {activeJob.added} · Updated {activeJob.updated} · Skipped {activeJob.skipped_duplicates}
                    </span>
                  </div>
                  <div className="h-2 rounded-full bg-white/8 overflow-hidden">
                    <div
                      className="h-full bg-gradient-to-r from-cyan-400 to-purple-400 transition-all duration-300"
                      style={{ width: `${progressPct}%` }}
                    />
                  </div>
                </div>
              )}
            </section>

            {/* Preview Selection Grid */}
            {activeJob?.status === "preview_ready" && activeJob.extracted_facts.length > 0 && (
              <section className="rounded-3xl bg-[#121526]/90 border border-amber-400/30 p-6 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h3
                      className="text-sm font-bold tracking-wider text-amber-200"
                      style={{ fontFamily: "var(--font-heading)" }}
                    >
                      PREVIEW EXTRACTED FACTS ({selectedIndices.size}/{activeJob.extracted_facts.length} SELECTED)
                    </h3>
                    <p className="text-xs text-slate-400 mt-0.5">
                      Toggle checkboxes or star suggestions before committing with contradiction hygiene + automatic backup.
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={committing || selectedIndices.size === 0}
                    onClick={handleCommitPreview}
                    className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-emerald-500/25 hover:bg-emerald-500/35 border border-emerald-400/45 text-xs font-bold text-emerald-100 cursor-pointer disabled:opacity-50"
                  >
                    <Check className="w-3.5 h-3.5" />
                    <span>{committing ? "Committing..." : "Commit Selected Facts"}</span>
                  </button>
                </div>

                <div className="space-y-2 max-h-96 overflow-y-auto pr-1">
                  {activeJob.extracted_facts.map((f, idx) => {
                    const checked = selectedIndices.has(idx);
                    const pinned = pinIndices.has(idx);
                    return (
                      <div
                        key={`prev-${idx}`}
                        className="flex items-center justify-between gap-3 p-3 rounded-xl bg-[#0b0d17] border border-white/10"
                      >
                        <label className="flex items-center gap-3 flex-1 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => {
                              setSelectedIndices((prev) => {
                                const nxt = new Set(prev);
                                if (nxt.has(idx)) nxt.delete(idx);
                                else nxt.add(idx);
                                return nxt;
                              });
                            }}
                            className="accent-cyan-400"
                          />
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] border shrink-0 ${
                              CATEGORY_BADGE_STYLES[f.category] || CATEGORY_BADGE_STYLES.general
                            }`}
                          >
                            {f.category}
                          </span>
                          <span className="text-sm text-slate-100">{f.fact}</span>
                        </label>

                        <button
                          type="button"
                          onClick={() => {
                            setPinIndices((prev) => {
                              const nxt = new Set(prev);
                              if (nxt.has(idx)) nxt.delete(idx);
                              else nxt.add(idx);
                              return nxt;
                            });
                          }}
                          className={`p-1.5 rounded-lg border cursor-pointer ${
                            pinned
                              ? "bg-amber-500/20 border-amber-400/45 text-amber-300"
                              : "bg-white/5 border-white/10 text-slate-500"
                          }`}
                          title="Pin on commit"
                        >
                          <Star className={`w-3.5 h-3.5 ${pinned ? "fill-amber-300" : ""}`} />
                        </button>
                      </div>
                    );
                  })}
                </div>
              </section>
            )}
          </div>
        )}

        {/* TAB 3: SESSION CONTINUITY & DIARY */}
        {activeTab === "continuity" && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 pb-10">
            <section className="rounded-3xl bg-[#121526]/90 border border-white/10 p-6 space-y-4">
              <h2
                className="text-sm font-bold tracking-wider text-cyan-200 flex items-center gap-2"
                style={{ fontFamily: "var(--font-heading)" }}
              >
                <History className="w-4 h-4 text-purple-300" />
                <span>CROSS-SESSION ROLLING SUMMARIES ({sessions.length})</span>
              </h2>
              {sessions.length === 0 ? (
                <p className="text-sm text-slate-400">
                  No saved session continuity summaries yet. Start a New Chat after a conversation to archive one cleanly.
                </p>
              ) : (
                <div className="space-y-3 max-h-[540px] overflow-y-auto pr-1">
                  {sessions.map((s) => (
                    <div
                      key={s.session_id}
                      className="p-4 rounded-2xl bg-[#0b0d17] border border-white/10 space-y-2"
                    >
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <span className="font-semibold text-purple-200">{s.session_id}</span>
                        <div className="flex items-center gap-2">
                          <span className="text-slate-400">{s.turn_count} turns</span>
                          {confirmDeleteSessionId === s.session_id ? (
                            <div className="inline-flex items-center gap-1">
                              <button
                                type="button"
                                onClick={() => handleDeleteSessionConfirmed(s.session_id)}
                                className="px-2 py-0.5 rounded bg-rose-500/30 border border-rose-400/50 text-rose-100 cursor-pointer"
                              >
                                Confirm?
                              </button>
                              <button
                                type="button"
                                onClick={() => setConfirmDeleteSessionId(null)}
                                className="px-2 py-0.5 rounded bg-white/5 text-slate-400 cursor-pointer"
                              >
                                Cancel
                              </button>
                            </div>
                          ) : (
                            <button
                              type="button"
                              onClick={() => setConfirmDeleteSessionId(s.session_id)}
                              className="p-1 rounded hover:bg-rose-500/15 text-rose-300 cursor-pointer"
                              aria-label="Prune session summary"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          )}
                        </div>
                      </div>
                      <pre className="whitespace-pre-wrap font-sans text-xs text-slate-200 leading-relaxed">
                        {s.summary}
                      </pre>
                      {s.open_threads && (
                        <p className="text-[11px] text-amber-200/90">Open thread: {s.open_threads}</p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </section>

            <section className="rounded-3xl bg-[#121526]/90 border border-white/10 p-6 flex flex-col gap-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2
                    className="text-sm font-bold tracking-wider text-amber-200 flex items-center gap-2"
                    style={{ fontFamily: "var(--font-heading)" }}
                  >
                    <BookOpen className="w-4 h-4 text-amber-300" />
                    <span>YUIDIARY.TXT EDITOR</span>
                  </h2>
                  {diaryPath && (
                    <p className="text-[11px] font-mono text-slate-500 truncate max-w-md mt-0.5">
                      {diaryPath}
                    </p>
                  )}
                </div>

                <button
                  type="button"
                  disabled={savingDiary}
                  onClick={handleSaveDiary}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-amber-500/20 hover:bg-amber-500/30 border border-amber-400/45 text-xs font-bold text-amber-100 cursor-pointer disabled:opacity-50"
                >
                  <Check className="w-3.5 h-3.5" />
                  <span>{savingDiary ? "Saving..." : "Save Diary (Auto-Backup)"}</span>
                </button>
              </div>

              <textarea
                rows={18}
                value={diaryContent}
                onChange={(e) => setDiaryContent(e.target.value)}
                placeholder="Diary notes..."
                className="w-full flex-1 px-4 py-3 rounded-2xl bg-[#0b0d17] border border-white/12 focus:border-amber-400/50 focus:outline-none text-xs font-mono text-slate-100 leading-relaxed resize-y"
              />
            </section>
          </div>
        )}
      </div>
    </div>
  );
}
