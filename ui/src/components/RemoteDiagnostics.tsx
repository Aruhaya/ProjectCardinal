import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  ArrowLeft,
  BellOff,
  Brain,
  Check,
  Copy,
  HardDrive,
  Mic,
  Moon,
  Power,
  RefreshCw,
  ShieldCheck,
  Smartphone,
  Terminal,
  Wifi,
  Workflow,
  X,
} from "lucide-react";
import { safeCopyText } from "../utils/clipboard";

interface DiagnosticsPayload {
  uptime_seconds: number;
  restart_count: number;
  ollama_status: { reachable: boolean; model: string; num_ctx: number };
  gemini_key_loaded: boolean;
  gemini_primary_model: string;
  active_mic: { name: string; index: number | null; wake_word_enabled: boolean };
  memory_count: number;
  diary_status: { exists: boolean; bytes: number; line_count: number };
  planner_mirror_status: { exists: boolean; quest_count: number; updated_at: string | null };
  startup: { enabled: boolean; method: string; task_name: string };
}

interface RemoteInfoPayload {
  remote_enabled: boolean;
  bound_to_lan?: boolean;
  port: number;
  lan_ip: string;
  lan_url: string;
  tailscale_installed: boolean;
  tailscale_running: boolean;
  tailscale_state: string;
  tailscale_ip: string | null;
  tailscale_dns: string | null;
  tailscale_url: string | null;
  serve_command: string;
  api_token_masked: string;
  has_token: boolean;
  pair_token: string | null;
  pair_url_lan: string;
  pair_url_tailscale: string | null;
  pair_qr_svg_lan: string;
  pair_qr_svg_tailscale: string;
}

interface ProactiveConfigPayload {
  briefings_enabled: boolean;
  dnd_enabled: boolean;
  quiet_hours_start: string;
  quiet_hours_end: string;
  min_briefing_interval_hours: number;
  morning_briefing_time?: string;
  morning_voice_wakeup?: boolean;
  night_owl_enabled?: boolean;
  night_owl_window_start?: string;
  night_owl_window_end?: string;
  night_owl_idle_minutes?: number;
  night_owl_auto_lock?: boolean;
}

interface ChiefStatusPayload {
  gmail: { configured: boolean; address_masked: string; has_password: boolean };
  telegram: { bot_configured: boolean; chat_id_configured: boolean; bot_token_masked: string; chat_id_masked: string };
  proactive_state: {
    morning_last_sent_at?: string | null;
    morning_last_mode?: string | null;
    night_owl_last_run_at?: string | null;
    night_owl_last_status?: string | null;
    night_owl_last_lock_at?: string | null;
  };
  last_sweep?: {
    trigger_source?: string;
    completed_at?: string;
    gmail_count?: number;
    whatsapp_chats?: number;
    whatsapp_messages?: number;
    items_extracted?: number;
    status?: string;
  } | null;
  open_tasks: Array<{
    id: number;
    source: string;
    chat_name: string;
    title: string;
    due_date: string;
    due_time: string;
    priority: string;
    created_date: string;
  }>;
}

interface MirrorQuestItem {
  id: string;
  title: string;
  due?: string;
  subject?: string;
  completed?: boolean;
}

const DEFAULT_FIREWALL_RULE =
  'New-NetFirewallRule -DisplayName "Project Yui LAN 8321" -Direction Inbound -Protocol TCP -LocalPort 8321 -Action Allow -Profile Private';

function getApiBase(): string {
  if (typeof window !== "undefined" && window.location.origin.includes(":8321")) {
    return window.location.origin;
  }
  return "http://localhost:8321";
}

function formatUptime(secs: number): string {
  const s = Math.max(0, Math.floor(secs));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m ${s % 60}s`;
}

interface RemoteDiagnosticsProps {
  onBackToChat?: () => void;
  onOpenMemoryVault?: () => void;
  onOpenRoutinesStudio?: () => void;
  onOpenMobilePreview?: () => void;
}

export function RemoteDiagnostics({
  onBackToChat,
  onOpenMemoryVault,
  onOpenRoutinesStudio,
  onOpenMobilePreview,
}: RemoteDiagnosticsProps) {
  const apiBase = getApiBase();
  const [diag, setDiag] = useState<DiagnosticsPayload | null>(null);
  const [remoteInfo, setRemoteInfo] = useState<RemoteInfoPayload | null>(null);
  const [proactiveCfg, setProactiveCfg] = useState<ProactiveConfigPayload>({
    briefings_enabled: true,
    dnd_enabled: false,
    quiet_hours_start: "01:00",
    quiet_hours_end: "07:30",
    min_briefing_interval_hours: 4,
    morning_briefing_time: "07:30",
    morning_voice_wakeup: true,
    night_owl_enabled: true,
    night_owl_window_start: "00:00",
    night_owl_window_end: "08:00",
    night_owl_idle_minutes: 15,
    night_owl_auto_lock: true,
  });
  const [chiefStatus, setChiefStatus] = useState<ChiefStatusPayload | null>(null);
  const [credGmailAddr, setCredGmailAddr] = useState<string>("");
  const [credGmailPw, setCredGmailPw] = useState<string>("");
  const [credTgToken, setCredTgToken] = useState<string>("");
  const [savingCreds, setSavingCreds] = useState<boolean>(false);
  const [detectingTg, setDetectingTg] = useState<boolean>(false);
  const [runningSweep, setRunningSweep] = useState<boolean>(false);
  const [testingTg, setTestingTg] = useState<boolean>(false);
  const [qrMode, setQrMode] = useState<"tailscale" | "lan">("tailscale");
  const [togglingStartup, setTogglingStartup] = useState<boolean>(false);
  const [togglingRemote, setTogglingRemote] = useState<boolean>(false);
  const [firewallCmd, setFirewallCmd] = useState<string>(DEFAULT_FIREWALL_RULE);
  const [mirrorQuests, setMirrorQuests] = useState<MirrorQuestItem[]>([]);
  const [clearingMirror, setClearingMirror] = useState<boolean>(false);
  const [savingProactive, setSavingProactive] = useState<boolean>(false);
  const [copiedTag, setCopiedTag] = useState<string>("");
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const loadAll = useCallback(async () => {
    try {
      const [dRes, rRes, pRes, mRes, cRes] = await Promise.all([
        fetch(`${apiBase}/api/system/diagnostics`),
        fetch(`${apiBase}/api/remote/info`),
        fetch(`${apiBase}/api/proactive/config`),
        fetch(`${apiBase}/api/planner/mirror`),
        fetch(`${apiBase}/api/chief-of-staff/status`),
      ]);
      if (dRes.ok) {
        setDiag(await dRes.json());
      }
      if (rRes.ok) {
        const rData = (await rRes.json()) as RemoteInfoPayload;
        setRemoteInfo(rData);
        if (!rData.pair_qr_svg_tailscale) {
          setQrMode("lan");
        }
      }
      if (pRes.ok) {
        const pData = await pRes.json();
        setProactiveCfg({
          briefings_enabled: Boolean(pData.briefings_enabled),
          dnd_enabled: Boolean(pData.dnd_enabled),
          quiet_hours_start: String(pData.quiet_hours_start ?? "01:00"),
          quiet_hours_end: String(pData.quiet_hours_end ?? "07:30"),
          min_briefing_interval_hours: Number(pData.min_briefing_interval_hours ?? 4),
          morning_briefing_time: String(pData.morning_briefing_time ?? "07:30"),
          morning_voice_wakeup: pData.morning_voice_wakeup !== false,
          night_owl_enabled: pData.night_owl_enabled !== false,
          night_owl_window_start: String(pData.night_owl_window_start ?? "00:00"),
          night_owl_window_end: String(pData.night_owl_window_end ?? "08:00"),
          night_owl_idle_minutes: Number(pData.night_owl_idle_minutes ?? 15),
          night_owl_auto_lock: pData.night_owl_auto_lock !== false,
        });
      }
      if (mRes.ok) {
        const mData = await mRes.json();
        setMirrorQuests(Array.isArray(mData.quests) ? mData.quests : []);
      }
      if (cRes.ok) {
        setChiefStatus(await cRes.json());
      }
    } catch {
      setFeedback({ kind: "err", text: "Could not load diagnostics or pairing info from backend." });
    }
  }, [apiBase]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const handleToggleStartup = async () => {
    if (!diag) return;
    setTogglingStartup(true);
    setFeedback(null);
    try {
      const next = !diag.startup.enabled;
      const res = await fetch(`${apiBase}/api/system/startup`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: next }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      await loadAll();
      setFeedback({
        kind: "ok",
        text: next ? "Enabled Windows boot auto-start (15s logon delay)." : "Disabled Windows boot auto-start.",
      });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Startup toggle failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    } finally {
      setTogglingStartup(false);
    }
  };

  const handleSaveProactive = async (overrides?: Partial<ProactiveConfigPayload>) => {
    const next = { ...proactiveCfg, ...(overrides || {}) };
    setProactiveCfg(next);
    setSavingProactive(true);
    try {
      const res = await fetch(`${apiBase}/api/proactive/config`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(next),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setFeedback({ kind: "ok", text: "Saved Do Not Disturb & briefing preferences." });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Failed saving proactive preferences: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    } finally {
      setSavingProactive(false);
    }
  };

  const handleToggleRemoteLan = async () => {
    if (!remoteInfo) return;
    setTogglingRemote(true);
    setFeedback(null);
    try {
      const next = !remoteInfo.remote_enabled;
      const res = await fetch(`${apiBase}/api/remote/toggle`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: next }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (data.firewall_command) {
        setFirewallCmd(String(data.firewall_command));
      }
      setRemoteInfo((prev) => (prev ? { ...prev, remote_enabled: Boolean(data.remote_enabled) } : prev));
      setFeedback({
        kind: "ok",
        text: next
          ? "Home LAN access (0.0.0.0:8321) saved — watchdog is rebinding backend (~3s)..."
          : "Reverted to Localhost Only (127.0.0.1:8321) — watchdog is rebinding backend...",
      });
      window.setTimeout(() => {
        loadAll();
      }, 3200);
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `LAN toggle failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    } finally {
      setTogglingRemote(false);
    }
  };

  const handleDeleteMirrorQuest = async (questId: string) => {
    try {
      const res = await fetch(`${apiBase}/api/planner/mirror/${encodeURIComponent(questId)}`, {
        method: "DELETE",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      await loadAll();
      setFeedback({ kind: "ok", text: "Removed cached quest from local mirror." });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Could not delete cached quest: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    }
  };

  const handleClearTestMirror = async () => {
    setClearingMirror(true);
    try {
      const res = await fetch(`${apiBase}/api/planner/mirror/clear-test`, { method: "POST" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      await loadAll();
      setFeedback({
        kind: "ok",
        text: data.removed > 0 ? `Cleared ${data.removed} stale test quest(s).` : "No stale test quests found.",
      });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Mirror cleanup failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    } finally {
      setClearingMirror(false);
    }
  };

  const handleSaveChiefCredentials = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingCreds(true);
    setFeedback(null);
    try {
      const res = await fetch(`${apiBase}/api/chief-of-staff/credentials`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          gmail_address: credGmailAddr || undefined,
          gmail_app_password: credGmailPw || undefined,
          telegram_bot_token: credTgToken || undefined,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setCredGmailPw("");
      setCredTgToken("");
      await loadAll();
      setFeedback({ kind: "ok", text: "Saved credentials cleanly to .env." });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Failed saving credentials: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    } finally {
      setSavingCreds(false);
    }
  };

  const handleDetectTelegramChat = async () => {
    setDetectingTg(true);
    setFeedback(null);
    try {
      const res = await fetch(`${apiBase}/api/chief-of-staff/telegram/detect`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ bot_token: credTgToken || undefined }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        setFeedback({ kind: "err", text: data.error || "Send 'hi' to your Telegram bot and retry." });
      } else {
        await loadAll();
        setFeedback({ kind: "ok", text: `Detected & saved Telegram Chat ID (${data.chat_id_masked}).` });
      }
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Telegram detect failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    } finally {
      setDetectingTg(false);
    }
  };

  const handleRunSweepNow = async () => {
    setRunningSweep(true);
    setFeedback(null);
    try {
      const res = await fetch(`${apiBase}/api/chief-of-staff/sweep`, { method: "POST" });
      const data = await res.json();
      await loadAll();
      setFeedback({
        kind: data.status === "error" ? "err" : "ok",
        text: `Sweep ${data.status}: Gmail ${data.gmail?.fetched_count ?? 0} | WhatsApp ${data.whatsapp?.chats_swept ?? 0} chats / ${data.whatsapp?.messages_seen ?? 0} msgs | Extracted ${data.items_extracted ?? 0} items.`,
      });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Comms sweep failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    } finally {
      setRunningSweep(false);
    }
  };

  const handleSendTestTelegram = async () => {
    setTestingTg(true);
    setFeedback(null);
    try {
      const res = await fetch(`${apiBase}/api/chief-of-staff/telegram/test`, { method: "POST" });
      const data = await res.json();
      setFeedback({
        kind: data.ok ? "ok" : "err",
        text: data.ok ? "Sent morning Chief-of-Staff briefing to Telegram!" : `Telegram push failed: ${data.error || "Unknown error"}`,
      });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: `Telegram test failed: ${err instanceof Error ? err.message : "Unknown error"}`,
      });
    } finally {
      setTestingTg(false);
    }
  };

  const handleCompleteChiefTask = async (id: number) => {
    try {
      const res = await fetch(`${apiBase}/api/chief-of-staff/tasks/${id}/done`, { method: "POST" });
      if (res.ok) {
        await loadAll();
        setFeedback({ kind: "ok", text: "Marked rollover task done." });
      }
    } catch {
      setFeedback({ kind: "err", text: "Failed marking task done." });
    }
  };

  const handleCopy = async (tag: string, text: string) => {
    const ok = await safeCopyText(text);
    if (ok) {
      setCopiedTag(tag);
      window.setTimeout(() => setCopiedTag(""), 1800);
    }
  };

  const activeQrSvg =
    qrMode === "tailscale" && remoteInfo?.pair_qr_svg_tailscale
      ? remoteInfo.pair_qr_svg_tailscale
      : remoteInfo?.pair_qr_svg_lan || "";
  const activePairUrl =
    qrMode === "tailscale" && remoteInfo?.pair_url_tailscale
      ? remoteInfo.pair_url_tailscale
      : remoteInfo?.pair_url_lan || "";

  return (
    <div className="h-screen w-screen overflow-y-auto bg-[#0b0d17] text-slate-100 selection:bg-cyan-400/25">
      <div className="max-w-6xl mx-auto px-5 py-7 space-y-6 pb-12">
        {/* Header */}
        <header className="flex flex-wrap items-center justify-between gap-4 pb-5 border-b border-white/10">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-2xl bg-gradient-to-br from-cyan-400/25 to-purple-500/25 border border-cyan-400/35 flex items-center justify-center shadow-[0_0_24px_rgba(34,211,238,0.2)]">
              <Smartphone className="w-5 h-5 text-cyan-300" />
            </div>
            <div>
              <h1
                className="text-xl sm:text-2xl font-bold tracking-wider text-slate-50"
                style={{ fontFamily: "var(--font-heading)" }}
              >
                REMOTE PAIRING &amp; DIAGNOSTICS
              </h1>
              <p className="text-xs text-slate-400">
                24/7 daemon health, quiet desk briefings, Windows startup &amp; local Tailscale QR pairing.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={loadAll}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white/5 hover:bg-white/10 border border-white/10 text-xs text-slate-300 cursor-pointer"
            >
              <RefreshCw className="w-3.5 h-3.5" />
              <span>Refresh</span>
            </button>

            {onOpenMobilePreview && (
              <button
                type="button"
                onClick={onOpenMobilePreview}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-emerald-500/15 hover:bg-emerald-500/25 border border-emerald-400/35 text-xs font-medium text-emerald-200 cursor-pointer"
              >
                <Smartphone className="w-3.5 h-3.5" />
                <span>Open /mobile PWA</span>
              </button>
            )}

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

        {/* Grid: Mobile QR Pairing + Diagnostics/Proactive */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {/* Local Mobile Pairing & Tailscale Card */}
          <section className="rounded-3xl bg-[#121526]/90 border border-white/10 p-6 space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2
                className="text-sm font-bold tracking-wider text-cyan-200 flex items-center gap-2"
                style={{ fontFamily: "var(--font-heading)" }}
              >
                <Wifi className="w-4 h-4 text-cyan-300" />
                <span>MOBILE COMPANION QR PAIRING</span>
              </h2>
              <span
                className={`px-2.5 py-0.5 rounded-full text-[11px] border ${
                  remoteInfo?.tailscale_running
                    ? "bg-emerald-500/15 border-emerald-400/35 text-emerald-200"
                    : "bg-amber-500/15 border-amber-400/35 text-amber-200"
                }`}
              >
                {remoteInfo?.tailscale_running
                  ? `Tailscale Online (${remoteInfo.tailscale_ip ?? "connected"})`
                  : remoteInfo?.tailscale_installed
                  ? `Tailscale: ${remoteInfo.tailscale_state}`
                  : "Tailscale Not Installed (LAN ready)"}
              </span>
            </div>

            {remoteInfo ? (
              <div className="space-y-4">
                {/* Home LAN 0.0.0.0:8321 One-Click Toggle */}
                <div className="p-3.5 rounded-2xl bg-[#0b0d17] border border-white/10 flex flex-wrap items-center justify-between gap-3">
                  <div className="min-w-0">
                    <div className="text-xs font-semibold text-slate-100">
                      Enable Home LAN Access (0.0.0.0:8321)
                    </div>
                    <div className="text-[11px] text-slate-400 mt-0.5 space-y-0.5">
                      <p>Required for phone pairing over Wi-Fi without Tailscale Serve.</p>
                      <p className={remoteInfo.bound_to_lan ? "text-emerald-300" : "text-amber-300/90"}>
                        Socket status: {remoteInfo.bound_to_lan ? `Listening on 0.0.0.0:${remoteInfo.port} (LAN ready)` : `Bound to localhost only (restart via tray to rebind)`}
                      </p>
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={togglingRemote}
                    onClick={handleToggleRemoteLan}
                    className={`px-3.5 py-1.5 rounded-xl border text-xs font-semibold cursor-pointer disabled:opacity-50 shrink-0 ${
                      remoteInfo.remote_enabled
                        ? "bg-emerald-500/20 border-emerald-400/45 text-emerald-200"
                        : "bg-amber-500/15 border-amber-400/40 text-amber-200 hover:bg-amber-500/25"
                    }`}
                  >
                    {togglingRemote ? "Rebinding..." : remoteInfo.remote_enabled ? "LAN ON (0.0.0.0)" : "LAN OFF — Turn ON"}
                  </button>
                </div>

                <div className="flex flex-col sm:flex-row items-center gap-5">
                  <div className="relative p-3 rounded-2xl bg-slate-50 border border-cyan-300/40 shrink-0 w-44 h-44 flex items-center justify-center overflow-hidden">
                    {activeQrSvg ? (
                      <div
                        className="w-full h-full [&>svg]:w-full [&>svg]:h-full"
                        dangerouslySetInnerHTML={{ __html: activeQrSvg }}
                      />
                    ) : (
                      <span className="text-xs text-slate-600 text-center px-2">
                        Set YUI_API_TOKEN to generate pairing QR
                      </span>
                    )}
                    {qrMode === "lan" && !remoteInfo.remote_enabled && !remoteInfo.tailscale_running && (
                      <div className="absolute inset-0 bg-[#0b0d17]/88 backdrop-blur-[2px] flex flex-col items-center justify-center text-center p-3">
                        <span className="text-[11px] font-semibold text-amber-200 leading-snug">
                          LAN Access is OFF — toggle ON above before scanning
                        </span>
                      </div>
                    )}
                  </div>

                  <div className="flex-1 space-y-3 min-w-0 w-full">
                  <div className="inline-flex p-1 rounded-xl bg-[#0b0d17] border border-white/10 gap-1">
                    {remoteInfo.pair_url_tailscale && (
                      <button
                        type="button"
                        onClick={() => setQrMode("tailscale")}
                        className={`px-3 py-1 rounded-lg text-xs cursor-pointer ${
                          qrMode === "tailscale"
                            ? "bg-cyan-500/20 border border-cyan-400/40 text-cyan-100"
                            : "text-slate-400"
                        }`}
                      >
                        Tailscale HTTPS
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => setQrMode("lan")}
                      className={`px-3 py-1 rounded-lg text-xs cursor-pointer ${
                        qrMode === "lan"
                          ? "bg-purple-500/20 border border-purple-400/40 text-purple-100"
                          : "text-slate-400"
                      }`}
                    >
                      Home LAN ({remoteInfo.lan_ip})
                    </button>
                  </div>

                  <div className="text-xs space-y-1">
                    <div className="text-slate-400">
                      Remote access: <span className="text-slate-200 font-medium">{remoteInfo.remote_enabled ? "Enabled (0.0.0.0)" : "Localhost Only (use Tailscale Serve)"}</span>
                    </div>
                    <div className="text-slate-400">
                      API Token: <span className="font-mono text-cyan-200">{remoteInfo.api_token_masked}</span>
                    </div>
                  </div>

                  {activePairUrl && (
                    <button
                      type="button"
                      onClick={() => handleCopy("pair", activePairUrl)}
                      className="w-full inline-flex items-center justify-between gap-2 px-3 py-2 rounded-xl bg-[#0b0d17] hover:bg-white/5 border border-white/12 text-xs text-slate-200 cursor-pointer"
                    >
                      <span className="truncate font-mono">{activePairUrl.replace(/#token=.*/, "#token=••••")}</span>
                      <span className="inline-flex items-center gap-1 text-cyan-300 shrink-0">
                        {copiedTag === "pair" ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                        <span>{copiedTag === "pair" ? "Copied" : "Copy Link"}</span>
                      </span>
                    </button>
                  )}
                </div>
              </div>
            </div>
            ) : (
              <p className="text-xs text-slate-400">Loading Tailscale &amp; pairing metadata...</p>
            )}

            <div className="p-3.5 rounded-2xl bg-[#0b0d17] border border-white/10 space-y-2">
              <div className="flex items-center justify-between text-xs text-slate-300">
                <span className="inline-flex items-center gap-1.5 font-medium">
                  <Terminal className="w-3.5 h-3.5 text-cyan-300" />
                  <span>Windows Firewall rule for Home LAN (Admin PowerShell)</span>
                </span>
                <button
                  type="button"
                  onClick={() => handleCopy("fw", firewallCmd)}
                  className="text-cyan-300 hover:text-cyan-200 cursor-pointer text-[11px]"
                >
                  {copiedTag === "fw" ? "Copied!" : "Copy Rule"}
                </button>
              </div>
              <code className="block text-[11px] font-mono text-cyan-200/90 break-all">
                {firewallCmd}
              </code>
            </div>

            <div className="p-3.5 rounded-2xl bg-[#0b0d17] border border-white/10 space-y-2">
              <div className="flex items-center justify-between text-xs text-slate-300">
                <span className="inline-flex items-center gap-1.5 font-medium">
                  <Terminal className="w-3.5 h-3.5 text-purple-300" />
                  <span>Zero-port-forwarding HTTPS Tailscale command</span>
                </span>
                <button
                  type="button"
                  onClick={() => handleCopy("ts", remoteInfo?.serve_command || "tailscale serve --https=443 http://127.0.0.1:8321")}
                  className="text-cyan-300 hover:text-cyan-200 cursor-pointer text-[11px]"
                >
                  {copiedTag === "ts" ? "Copied!" : "Copy Command"}
                </button>
              </div>
              <code className="block text-xs font-mono text-purple-200 break-all">
                {remoteInfo?.serve_command || "tailscale serve --https=443 http://127.0.0.1:8321"}
              </code>
            </div>
          </section>

          {/* Proactive DND & Quiet Hours + Startup Toggle */}
          <section className="rounded-3xl bg-[#121526]/90 border border-white/10 p-6 space-y-5">
            <h2
              className="text-sm font-bold tracking-wider text-purple-200 flex items-center gap-2"
              style={{ fontFamily: "var(--font-heading)" }}
            >
              <Moon className="w-4 h-4 text-amber-300" />
              <span>PROACTIVE BRIEFINGS, DND &amp; BOOT STARTUP</span>
            </h2>

            {/* Startup permanence toggle */}
            <div className="p-4 rounded-2xl bg-[#0b0d17] border border-white/10 flex items-center justify-between gap-3">
              <div>
                <div className="text-sm font-medium text-slate-100 flex items-center gap-2">
                  <Power className="w-4 h-4 text-emerald-300" />
                  <span>Launch Yui on Windows Startup</span>
                </div>
                <p className="text-xs text-slate-400 mt-0.5">
                  Status: {diag?.startup?.enabled ? `Enabled (${diag.startup.method})` : "Disabled"} · 15s driver delay
                </p>
              </div>
              <button
                type="button"
                disabled={togglingStartup || !diag}
                onClick={handleToggleStartup}
                className={`px-4 py-2 rounded-xl border text-xs font-semibold cursor-pointer disabled:opacity-50 ${
                  diag?.startup?.enabled
                    ? "bg-emerald-500/20 border-emerald-400/45 text-emerald-200"
                    : "bg-white/5 border-white/15 text-slate-300 hover:bg-white/10"
                }`}
              >
                {togglingStartup ? "Applying..." : diag?.startup?.enabled ? "Enabled" : "Disabled"}
              </button>
            </div>

            {/* Proactive switches */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <button
                type="button"
                onClick={() => handleSaveProactive({ briefings_enabled: !proactiveCfg.briefings_enabled })}
                className={`p-3.5 rounded-2xl border text-left transition-colors cursor-pointer ${
                  proactiveCfg.briefings_enabled
                    ? "bg-cyan-500/15 border-cyan-400/40 text-cyan-100"
                    : "bg-[#0b0d17] border-white/10 text-slate-400"
                }`}
              >
                <div className="text-xs font-semibold">Quiet Desk Briefings</div>
                <div className="text-[11px] opacity-80 mt-0.5">
                  {proactiveCfg.briefings_enabled ? "ON (Silent inline card)" : "OFF"}
                </div>
              </button>

              <button
                type="button"
                onClick={() => handleSaveProactive({ dnd_enabled: !proactiveCfg.dnd_enabled })}
                className={`p-3.5 rounded-2xl border text-left transition-colors cursor-pointer ${
                  proactiveCfg.dnd_enabled
                    ? "bg-amber-500/20 border-amber-400/45 text-amber-200"
                    : "bg-[#0b0d17] border-white/10 text-slate-300"
                }`}
              >
                <div className="text-xs font-semibold flex items-center gap-1.5">
                  <BellOff className="w-3.5 h-3.5" />
                  <span>Do Not Disturb (DND)</span>
                </div>
                <div className="text-[11px] opacity-80 mt-0.5">
                  {proactiveCfg.dnd_enabled ? "ON — suppressing proactive/TTS alerts" : "OFF"}
                </div>
              </button>
            </div>

            <div className="grid grid-cols-3 gap-3 items-end">
              <label className="block space-y-1">
                <span className="text-[11px] text-slate-400">Quiet Start</span>
                <input
                  type="text"
                  value={proactiveCfg.quiet_hours_start}
                  onChange={(e) => setProactiveCfg((p) => ({ ...p, quiet_hours_start: e.target.value }))}
                  className="w-full px-3 py-2 rounded-xl bg-[#0b0d17] border border-white/12 text-xs text-slate-100 font-mono"
                />
              </label>
              <label className="block space-y-1">
                <span className="text-[11px] text-slate-400">Quiet End</span>
                <input
                  type="text"
                  value={proactiveCfg.quiet_hours_end}
                  onChange={(e) => setProactiveCfg((p) => ({ ...p, quiet_hours_end: e.target.value }))}
                  className="w-full px-3 py-2 rounded-xl bg-[#0b0d17] border border-white/12 text-xs text-slate-100 font-mono"
                />
              </label>
              <button
                type="button"
                disabled={savingProactive}
                onClick={() => handleSaveProactive()}
                className="px-3 py-2 rounded-xl bg-purple-500/25 hover:bg-purple-500/35 border border-purple-400/45 text-xs font-semibold text-purple-100 cursor-pointer"
              >
                {savingProactive ? "Saving..." : "Save Hours"}
              </button>
            </div>
          </section>
        </div>

        {/* System Diagnostics Cards */}
        <section className="rounded-3xl bg-[#121526]/90 border border-white/10 p-6 space-y-4">
          <h2
            className="text-sm font-bold tracking-wider text-slate-200 flex items-center gap-2"
            style={{ fontFamily: "var(--font-heading)" }}
          >
            <Activity className="w-4 h-4 text-emerald-300" />
            <span>SYSTEM DIAGNOSTICS</span>
          </h2>

          {diag ? (
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div className="p-3.5 rounded-2xl bg-[#0b0d17] border border-white/10">
                <div className="text-[11px] text-slate-400">Backend Uptime</div>
                <div className="text-base font-semibold text-cyan-200 mt-0.5">{formatUptime(diag.uptime_seconds)}</div>
                <div className="text-[10px] text-slate-500 mt-0.5">Watchdog restarts: {diag.restart_count}</div>
              </div>

              <div className="p-3.5 rounded-2xl bg-[#0b0d17] border border-white/10">
                <div className="text-[11px] text-slate-400">Local &amp; Cloud Models</div>
                <div className={`text-sm font-semibold mt-0.5 ${diag.ollama_status.reachable ? "text-emerald-300" : "text-amber-300"}`}>
                  Ollama {diag.ollama_status.reachable ? "Online" : "Offline"} (ctx {diag.ollama_status.num_ctx})
                </div>
                <div className="text-[10px] text-slate-500 mt-0.5">
                  Gemini key: {diag.gemini_key_loaded ? "Loaded" : "Missing"}
                </div>
              </div>

              <div className="p-3.5 rounded-2xl bg-[#0b0d17] border border-white/10">
                <div className="text-[11px] text-slate-400 flex items-center gap-1">
                  <Mic className="w-3 h-3" />
                  <span>Audio Input</span>
                </div>
                <div className="text-sm font-semibold text-slate-100 truncate mt-0.5">
                  {diag.active_mic.name || "Default Mic"}
                </div>
                <div className="text-[10px] text-slate-500 mt-0.5">
                  Wake word: {diag.active_mic.wake_word_enabled ? "ON" : "OFF"}
                </div>
              </div>

              <div className="p-3.5 rounded-2xl bg-[#0b0d17] border border-white/10">
                <div className="text-[11px] text-slate-400 flex items-center gap-1">
                  <HardDrive className="w-3 h-3" />
                  <span>Memory &amp; Planner</span>
                </div>
                <div className="text-sm font-semibold text-purple-200 mt-0.5">{diag.memory_count} Chroma facts</div>
                <div className="text-[10px] text-slate-500 mt-0.5">
                  Diary: {diag.diary_status.line_count} lines · Mirror: {diag.planner_mirror_status.quest_count} quests
                </div>
              </div>
            </div>
          ) : (
            <div className="text-xs text-slate-400 flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-cyan-300" />
              <span>Loading system diagnostics...</span>
            </div>
          )}

          {/* Cached Mirror Quests */}
          <div className="pt-3 border-t border-white/10 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-slate-300">
                Cached Planner Mirror Quests ({mirrorQuests.length})
              </span>
              <button
                type="button"
                disabled={clearingMirror}
                onClick={handleClearTestMirror}
                className="px-2.5 py-1 rounded-lg bg-white/5 hover:bg-white/10 border border-white/15 text-[11px] text-slate-200 cursor-pointer disabled:opacity-50"
              >
                {clearingMirror ? "Clearing..." : "Clear Test Entries"}
              </button>
            </div>
            {mirrorQuests.length === 0 ? (
              <p className="text-xs text-slate-500">Local planner mirror has no cached quests.</p>
            ) : (
              <div className="space-y-1.5 max-h-48 overflow-y-auto pr-1">
                {mirrorQuests.map((q) => (
                  <div
                    key={q.id}
                    className="flex items-center justify-between gap-2 px-3 py-2 rounded-xl bg-[#0b0d17] border border-white/10 text-xs"
                  >
                    <div className="min-w-0 truncate">
                      <span className="text-slate-100 font-medium">{q.title}</span>
                      {q.due && <span className="text-slate-400 ml-2 text-[11px]">Due: {q.due}</span>}
                    </div>
                    <button
                      type="button"
                      onClick={() => handleDeleteMirrorQuest(q.id)}
                      className="px-2 py-0.5 rounded-lg bg-rose-500/15 hover:bg-rose-500/25 border border-rose-400/35 text-[11px] text-rose-200 cursor-pointer shrink-0"
                    >
                      Clear
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>

        {/* Morning Chief-of-Staff & Night Owl Panel */}
        <section className="rounded-3xl bg-[#121526]/90 border border-cyan-400/20 p-6 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2
              className="text-sm font-bold tracking-wider text-cyan-200 flex items-center gap-2"
              style={{ fontFamily: "var(--font-heading)" }}
            >
              <ShieldCheck className="w-4 h-4 text-purple-300" />
              <span>MORNING CHIEF-OF-STAFF &amp; NIGHT OWL</span>
            </h2>

            <div className="flex flex-wrap items-center gap-2 text-[11px]">
              <span
                className={`px-2.5 py-0.5 rounded-full border ${
                  chiefStatus?.gmail.configured
                    ? "bg-emerald-500/15 border-emerald-400/35 text-emerald-200"
                    : "bg-amber-500/15 border-amber-400/35 text-amber-200"
                }`}
              >
                Gmail IMAP: {chiefStatus?.gmail.configured ? chiefStatus.gmail.address_masked : "Needs Address / Pw"}
              </span>
              <span
                className={`px-2.5 py-0.5 rounded-full border ${
                  chiefStatus?.telegram.bot_configured && chiefStatus?.telegram.chat_id_configured
                    ? "bg-emerald-500/15 border-emerald-400/35 text-emerald-200"
                    : "bg-amber-500/15 border-amber-400/35 text-amber-200"
                }`}
              >
                Telegram:{" "}
                {chiefStatus?.telegram.chat_id_configured
                  ? `Connected (${chiefStatus.telegram.chat_id_masked})`
                  : chiefStatus?.telegram.bot_configured
                  ? "Bot Ready — Needs Chat ID"
                  : "Unset"}
              </span>
            </div>
          </div>

          {/* Telemetry & Trigger Actions */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
            <div className="p-3.5 rounded-2xl bg-[#0b0d17] border border-white/10 space-y-1">
              <div className="text-[11px] text-slate-400">Last Comms Sweep (Gmail + WhatsApp Top 10)</div>
              <div className="text-slate-100 font-medium">
                {chiefStatus?.last_sweep
                  ? `${chiefStatus.last_sweep.trigger_source} (${chiefStatus.last_sweep.status}) · Gmail ${chiefStatus.last_sweep.gmail_count ?? 0} · WA ${chiefStatus.last_sweep.whatsapp_chats ?? 0} chats/${chiefStatus.last_sweep.whatsapp_messages ?? 0} msgs`
                  : "No sweep recorded yet"}
              </div>
            </div>
            <div className="p-3.5 rounded-2xl bg-[#0b0d17] border border-white/10 space-y-1">
              <div className="text-[11px] text-slate-400">Night Owl &amp; Morning Wake-Up Status</div>
              <div className="text-slate-100 font-medium">
                Night Owl:{" "}
                {chiefStatus?.proactive_state.night_owl_last_lock_at
                  ? `Locked at ${new Date(chiefStatus.proactive_state.night_owl_last_lock_at).toLocaleTimeString()}`
                  : chiefStatus?.proactive_state.night_owl_last_status || "Armed (idle window)"}
                {" · "}
                Morning:{" "}
                {chiefStatus?.proactive_state.morning_last_mode || "Scheduled"}
              </div>
            </div>
          </div>

          {/* Credentials & Chat-ID Auto-Detect */}
          <form onSubmit={handleSaveChiefCredentials} className="p-4 rounded-2xl bg-[#0b0d17] border border-white/10 space-y-3">
            <div className="text-xs font-semibold text-slate-200">Gmail IMAP &amp; Telegram Bot Credentials (.env, write-only secrets)</div>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <label className="block space-y-1">
                <span className="text-[11px] text-slate-400">Gmail Address ({chiefStatus?.gmail.address_masked ?? "unset"})</span>
                <input
                  type="email"
                  value={credGmailAddr}
                  onChange={(e) => setCredGmailAddr(e.target.value)}
                  placeholder="you@gmail.com"
                  className="w-full px-3 py-2 rounded-xl bg-[#121526] border border-white/12 text-xs text-slate-100"
                />
              </label>
              <label className="block space-y-1">
                <span className="text-[11px] text-slate-400">Gmail App Password ({chiefStatus?.gmail.has_password ? "set" : "unset"})</span>
                <input
                  type="password"
                  value={credGmailPw}
                  onChange={(e) => setCredGmailPw(e.target.value)}
                  placeholder="16-char app password (blank = keep)"
                  className="w-full px-3 py-2 rounded-xl bg-[#121526] border border-white/12 text-xs text-slate-100"
                />
              </label>
              <label className="block space-y-1">
                <span className="text-[11px] text-slate-400">Telegram Bot Token ({chiefStatus?.telegram.bot_token_masked ?? "unset"})</span>
                <input
                  type="password"
                  value={credTgToken}
                  onChange={(e) => setCredTgToken(e.target.value)}
                  placeholder="Bot token (blank = keep)"
                  className="w-full px-3 py-2 rounded-xl bg-[#121526] border border-white/12 text-xs text-slate-100"
                />
              </label>
            </div>
            <div className="flex flex-wrap items-center gap-2 pt-1">
              <button
                type="submit"
                disabled={savingCreds}
                className="px-3.5 py-1.5 rounded-xl bg-cyan-500/20 hover:bg-cyan-500/30 border border-cyan-400/40 text-xs font-semibold text-cyan-100 cursor-pointer disabled:opacity-50"
              >
                {savingCreds ? "Saving..." : "Save Credentials"}
              </button>
              <button
                type="button"
                disabled={detectingTg}
                onClick={handleDetectTelegramChat}
                className="px-3.5 py-1.5 rounded-xl bg-purple-500/20 hover:bg-purple-500/30 border border-purple-400/40 text-xs font-semibold text-purple-100 cursor-pointer disabled:opacity-50"
              >
                {detectingTg ? "Detecting..." : "Auto-Detect Chat ID"}
              </button>
              <button
                type="button"
                disabled={runningSweep}
                onClick={handleRunSweepNow}
                className="px-3.5 py-1.5 rounded-xl bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-400/40 text-xs font-semibold text-emerald-100 cursor-pointer disabled:opacity-50"
              >
                {runningSweep ? "Sweeping..." : "Run Full Sweep Now"}
              </button>
              <button
                type="button"
                disabled={testingTg}
                onClick={handleSendTestTelegram}
                className="px-3.5 py-1.5 rounded-xl bg-amber-500/20 hover:bg-amber-500/30 border border-amber-400/40 text-xs font-semibold text-amber-100 cursor-pointer disabled:opacity-50"
              >
                {testingTg ? "Sending..." : "Send Test Telegram Push"}
              </button>
            </div>
          </form>

          {/* Morning & Night Owl Schedule Controls */}
          <div className="p-4 rounded-2xl bg-[#0b0d17] border border-white/10 space-y-3">
            <div className="text-xs font-semibold text-slate-200">Morning Wake-Up &amp; Night Owl Idle Lock Settings</div>
            <div className="grid grid-cols-2 sm:grid-cols-6 gap-3 items-end">
              <label className="block space-y-1">
                <span className="text-[11px] text-slate-400">Morning Time</span>
                <input
                  type="text"
                  value={proactiveCfg.morning_briefing_time ?? "07:30"}
                  onChange={(e) => setProactiveCfg((p) => ({ ...p, morning_briefing_time: e.target.value }))}
                  className="w-full px-2.5 py-1.5 rounded-xl bg-[#121526] border border-white/12 text-xs text-slate-100 font-mono"
                />
              </label>
              <label className="block space-y-1">
                <span className="text-[11px] text-slate-400">Night Start</span>
                <input
                  type="text"
                  value={proactiveCfg.night_owl_window_start ?? "00:00"}
                  onChange={(e) => setProactiveCfg((p) => ({ ...p, night_owl_window_start: e.target.value }))}
                  className="w-full px-2.5 py-1.5 rounded-xl bg-[#121526] border border-white/12 text-xs text-slate-100 font-mono"
                />
              </label>
              <label className="block space-y-1">
                <span className="text-[11px] text-slate-400">Night End</span>
                <input
                  type="text"
                  value={proactiveCfg.night_owl_window_end ?? "08:00"}
                  onChange={(e) => setProactiveCfg((p) => ({ ...p, night_owl_window_end: e.target.value }))}
                  className="w-full px-2.5 py-1.5 rounded-xl bg-[#121526] border border-white/12 text-xs text-slate-100 font-mono"
                />
              </label>
              <label className="block space-y-1">
                <span className="text-[11px] text-slate-400">Idle (mins)</span>
                <input
                  type="number"
                  min={1}
                  max={180}
                  value={proactiveCfg.night_owl_idle_minutes ?? 15}
                  onChange={(e) => setProactiveCfg((p) => ({ ...p, night_owl_idle_minutes: Number(e.target.value || 15) }))}
                  className="w-full px-2.5 py-1.5 rounded-xl bg-[#121526] border border-white/12 text-xs text-slate-100 font-mono"
                />
              </label>
              <button
                type="button"
                onClick={() => handleSaveProactive({ night_owl_enabled: !proactiveCfg.night_owl_enabled })}
                className={`px-2.5 py-1.5 rounded-xl border text-xs font-medium cursor-pointer ${
                  proactiveCfg.night_owl_enabled
                    ? "bg-purple-500/20 border-purple-400/45 text-purple-200"
                    : "bg-[#121526] border-white/10 text-slate-400"
                }`}
              >
                Night Owl: {proactiveCfg.night_owl_enabled ? "ON" : "OFF"}
              </button>
              <button
                type="button"
                onClick={() => handleSaveProactive({ night_owl_auto_lock: !proactiveCfg.night_owl_auto_lock })}
                className={`px-2.5 py-1.5 rounded-xl border text-xs font-medium cursor-pointer ${
                  proactiveCfg.night_owl_auto_lock
                    ? "bg-emerald-500/20 border-emerald-400/45 text-emerald-200"
                    : "bg-[#121526] border-white/10 text-slate-400"
                }`}
              >
                Auto-Lock: {proactiveCfg.night_owl_auto_lock ? "ON" : "OFF"}
              </button>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => handleSaveProactive({ morning_voice_wakeup: !proactiveCfg.morning_voice_wakeup })}
                className={`px-3 py-1.5 rounded-xl border text-xs font-medium cursor-pointer ${
                  proactiveCfg.morning_voice_wakeup
                    ? "bg-cyan-500/20 border-cyan-400/45 text-cyan-200"
                    : "bg-[#121526] border-white/10 text-slate-400"
                }`}
              >
                Voice Wake-Up: {proactiveCfg.morning_voice_wakeup ? "ON" : "OFF"}
              </button>
              <button
                type="button"
                disabled={savingProactive}
                onClick={() => handleSaveProactive()}
                className="px-4 py-1.5 rounded-xl bg-cyan-500/20 hover:bg-cyan-500/30 border border-cyan-400/40 text-xs font-semibold text-cyan-100 cursor-pointer"
              >
                {savingProactive ? "Saving..." : "Save Schedule & Thresholds"}
              </button>
            </div>
          </div>

          {/* Open Rollover Action Items */}
          <div className="space-y-2">
            <div className="text-xs font-semibold text-slate-300">
              Open Rollover &amp; Briefing Tasks ({chiefStatus?.open_tasks.length ?? 0})
            </div>
            {!chiefStatus || chiefStatus.open_tasks.length === 0 ? (
              <p className="text-xs text-slate-500">No open carried-over or newly extracted comms tasks.</p>
            ) : (
              <div className="space-y-1.5 max-h-56 overflow-y-auto pr-1">
                {chiefStatus.open_tasks.map((t) => (
                  <div
                    key={t.id}
                    className="flex items-center justify-between gap-3 px-3.5 py-2.5 rounded-xl bg-[#0b0d17] border border-white/10 text-xs"
                  >
                    <div className="min-w-0">
                      <div className="text-slate-100 font-medium truncate">{t.title}</div>
                      <div className="text-[11px] text-slate-400">
                        {t.source.toUpperCase()} {t.chat_name ? `· ${t.chat_name}` : ""}{" "}
                        {t.due_date ? `· Due: ${t.due_date}${t.due_time ? " " + t.due_time : ""}` : ""}{" "}
                        · Priority: {t.priority}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => handleCompleteChiefTask(t.id)}
                      className="px-2.5 py-1 rounded-lg bg-emerald-500/15 hover:bg-emerald-500/25 border border-emerald-400/35 text-[11px] font-medium text-emerald-200 cursor-pointer shrink-0"
                    >
                      Mark Done
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
