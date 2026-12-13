import { useEffect, useRef, useState } from "react";
import {
  BellOff,
  Brain,
  Cpu,
  Eye,
  EyeOff,
  HardDrive,
  Menu,
  MessageSquarePlus,
  Minimize2,
  Moon,
  Radio,
  Shield,
  SlidersHorizontal,
  Smartphone,
  Volume2,
  VolumeX,
  Workflow,
  Zap,
} from "lucide-react";
import type { Budget, SystemStats } from "../types";

interface StatusBarProps {
  systemStats: SystemStats | null;
  budget: Budget | null;
  routingMode: string;
  ttsMuted: boolean;
  voiceOpen: boolean;
  routinesDrawerOpen: boolean;
  focusGuardActive: boolean;
  focusGuardPaused: boolean;
  liveActive: boolean;
  liveScreenShare: boolean;
  onToggleMute: () => void;
  onToggleVoiceSettings: () => void;
  onToggleRoutinesDrawer: () => void;
  onOpenRoutinesStudio: () => void;
  onOpenMemoryVault?: () => void;
  onOpenRemotePairing?: () => void;
  dndEnabled?: boolean;
  onToggleDnd?: () => void;
  onToggleFocusGuard: () => void;
  onToggleLive: () => void;
  onToggleLiveScreen: () => void;
  onNewChat?: () => void;
  onCollapse?: () => void;
}

export function StatusBar({
  systemStats,
  budget,
  routingMode,
  ttsMuted,
  voiceOpen,
  routinesDrawerOpen,
  focusGuardActive,
  focusGuardPaused,
  liveActive,
  liveScreenShare,
  onToggleMute,
  onToggleVoiceSettings,
  onToggleRoutinesDrawer,
  onOpenRoutinesStudio,
  onOpenMemoryVault,
  onOpenRemotePairing,
  dndEnabled = false,
  onToggleDnd,
  onToggleFocusGuard,
  onToggleLive,
  onToggleLiveScreen,
  onNewChat,
  onCollapse,
}: StatusBarProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const spent = budget?.spent ?? 0;
  const limit = budget?.limit ?? 2000;
  const budgetPct = budget?.percent ?? (limit > 0 ? (spent / limit) * 100 : 0);

  useEffect(() => {
    if (!menuOpen) return;
    const onDown = (ev: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(ev.target as Node)) {
        setMenuOpen(false);
      }
    };
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [menuOpen]);

  return (
    <header className="relative z-30 drag-region px-3 py-2.5 border-b border-white/10 bg-[#0d0d16]/95 backdrop-blur-xl flex items-center justify-between gap-2">
      <div className="flex items-center gap-2 shrink-0">
        <div
          className={`w-2 h-2 rounded-full shrink-0 ${
            liveActive
              ? "bg-fuchsia-400 shadow-[0_0_10px_#e879f9] animate-pulse"
              : "bg-cyan-400 shadow-[0_0_8px_#00d4ff]"
          }`}
        />
        <h1
          className="text-xs font-bold tracking-wider text-slate-100 whitespace-nowrap"
          style={{ fontFamily: "var(--font-heading)" }}
        >
          PROJECT YUI
        </h1>
      </div>

      <div className="no-drag flex items-center gap-1.5 text-[10px] text-slate-400 shrink-0">
        <button
          type="button"
          onClick={onToggleLive}
          className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold border transition-all cursor-pointer ${
            liveActive
              ? "bg-fuchsia-500/25 border-fuchsia-400/60 text-fuchsia-200 shadow-[0_0_12px_rgba(232,121,249,0.45)]"
              : "bg-white/5 border-white/15 text-slate-300 hover:border-fuchsia-400/40 hover:text-fuchsia-200"
          }`}
        >
          <Radio className={`w-2.5 h-2.5 ${liveActive ? "animate-pulse" : ""}`} />
          <span>LIVE</span>
        </button>

        {liveActive && (
          <button
            type="button"
            onClick={onToggleLiveScreen}
            aria-label={liveScreenShare ? "Pause screen share eyes" : "Enable screen share eyes"}
            className={`p-1 rounded-lg border transition-colors cursor-pointer ${
              liveScreenShare
                ? "bg-cyan-500/20 border-cyan-400/40 text-cyan-200"
                : "bg-white/5 border-white/10 text-slate-400"
            }`}
          >
            {liveScreenShare ? <Eye className="w-3 h-3" /> : <EyeOff className="w-3 h-3" />}
          </button>
        )}

        <button
          type="button"
          onClick={onToggleFocusGuard}
          className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[9px] font-medium border transition-colors cursor-pointer ${
            focusGuardActive
              ? "bg-amber-500/20 border-amber-400/45 text-amber-200"
              : focusGuardPaused
              ? "bg-slate-500/20 border-slate-400/35 text-slate-300"
              : "bg-white/5 border-white/10 text-slate-400 hover:text-amber-200"
          }`}
        >
          <Shield className="w-2.5 h-2.5" />
          <span>{focusGuardActive ? "FG ON" : focusGuardPaused ? "FG PAUSE" : "FG OFF"}</span>
        </button>

        {onNewChat && (
          <button
            type="button"
            onClick={onNewChat}
            aria-label="Start fresh chat"
            title="Start fresh chat (memories preserved)"
            className="p-1 rounded-lg hover:bg-white/10 text-cyan-300 hover:text-cyan-100 transition-colors cursor-pointer"
          >
            <MessageSquarePlus className="w-3.5 h-3.5" />
          </button>
        )}

        <button
          type="button"
          onClick={onToggleMute}
          aria-label={ttsMuted ? "Unmute voice output" : "Mute voice output"}
          className={`p-1 rounded-lg hover:bg-white/10 transition-colors cursor-pointer ${
            ttsMuted ? "text-rose-400" : "text-cyan-300"
          }`}
        >
          {ttsMuted ? <VolumeX className="w-3.5 h-3.5" /> : <Volume2 className="w-3.5 h-3.5" />}
        </button>

        <div className="relative" ref={menuRef}>
          <button
            type="button"
            onClick={() => setMenuOpen((prev) => !prev)}
            aria-label="Open Yui menu"
            title="Routines, Memory, Remote & Voice Settings"
            className={`p-1 rounded-lg hover:bg-white/10 transition-colors cursor-pointer ${
              menuOpen || voiceOpen || routinesDrawerOpen
                ? "text-cyan-300 bg-white/10"
                : "text-slate-300 hover:text-cyan-200"
            }`}
          >
            <Menu className="w-3.5 h-3.5" />
          </button>

          {menuOpen && (
            <div
              className="no-drag absolute right-0 top-full mt-2 w-56 rounded-2xl bg-[#0e101c] border border-cyan-400/25 shadow-[0_12px_40px_rgba(0,0,0,0.65)] p-1.5 space-y-1 z-[9998]"
              style={{ WebkitAppRegion: "no-drag" } as React.CSSProperties}
            >
              <button
                type="button"
                onClick={() => {
                  setMenuOpen(false);
                  onToggleRoutinesDrawer();
                }}
                className="w-full px-2.5 py-1.5 rounded-xl hover:bg-white/8 text-left text-xs text-purple-200 flex items-center justify-between cursor-pointer"
              >
                <span className="inline-flex items-center gap-2">
                  <Zap className="w-3.5 h-3.5 text-purple-300" />
                  <span>Quick Routines</span>
                </span>
                {routinesDrawerOpen && <span className="text-[10px] text-cyan-300">Open</span>}
              </button>

              <button
                type="button"
                onClick={() => {
                  setMenuOpen(false);
                  onOpenRoutinesStudio();
                }}
                className="w-full px-2.5 py-1.5 rounded-xl hover:bg-white/8 text-left text-xs text-slate-200 flex items-center gap-2 cursor-pointer"
              >
                <Workflow className="w-3.5 h-3.5 text-purple-300" />
                <span>Routines Studio</span>
              </button>

              {onOpenMemoryVault && (
                <button
                  type="button"
                  onClick={() => {
                    setMenuOpen(false);
                    onOpenMemoryVault();
                  }}
                  className="w-full px-2.5 py-1.5 rounded-xl hover:bg-white/8 text-left text-xs text-slate-200 flex items-center gap-2 cursor-pointer"
                >
                  <Brain className="w-3.5 h-3.5 text-cyan-300" />
                  <span>Memory Vault</span>
                </button>
              )}

              {onOpenRemotePairing && (
                <button
                  type="button"
                  onClick={() => {
                    setMenuOpen(false);
                    onOpenRemotePairing();
                  }}
                  className="w-full px-2.5 py-1.5 rounded-xl hover:bg-white/8 text-left text-xs text-slate-200 flex items-center gap-2 cursor-pointer"
                >
                  <Smartphone className="w-3.5 h-3.5 text-cyan-300" />
                  <span>Remote, Telegram &amp; Night Owl</span>
                </button>
              )}

              {onToggleDnd && (
                <button
                  type="button"
                  onClick={() => {
                    onToggleDnd();
                  }}
                  className="w-full px-2.5 py-1.5 rounded-xl hover:bg-white/8 text-left text-xs text-slate-200 flex items-center justify-between cursor-pointer"
                >
                  <span className="inline-flex items-center gap-2">
                    {dndEnabled ? (
                      <BellOff className="w-3.5 h-3.5 text-amber-300" />
                    ) : (
                      <Moon className="w-3.5 h-3.5 text-slate-400" />
                    )}
                    <span>Do Not Disturb</span>
                  </span>
                  <span
                    className={`px-1.5 py-0.5 rounded text-[10px] font-semibold ${
                      dndEnabled
                        ? "bg-amber-500/20 text-amber-200"
                        : "bg-white/5 text-slate-400"
                    }`}
                  >
                    {dndEnabled ? "ON" : "OFF"}
                  </span>
                </button>
              )}

              <button
                type="button"
                data-voice-toggle="true"
                onClick={() => {
                  setMenuOpen(false);
                  onToggleVoiceSettings();
                }}
                className="w-full px-2.5 py-1.5 rounded-xl hover:bg-white/8 text-left text-xs text-slate-200 flex items-center justify-between cursor-pointer"
              >
                <span className="inline-flex items-center gap-2">
                  <SlidersHorizontal className="w-3.5 h-3.5 text-cyan-300" />
                  <span>Voice &amp; Mic Settings</span>
                </span>
                {voiceOpen && <span className="text-[10px] text-cyan-300">Open</span>}
              </button>

              <div className="pt-1.5 mt-1 border-t border-white/10 px-2 py-1 flex items-center justify-between text-[10px] text-slate-400">
                <span className="inline-flex items-center gap-1">
                  <Cpu className="w-3 h-3 text-cyan-400" />
                  {systemStats ? `${Math.round(systemStats.cpu_percent)}%` : "--"}
                  <HardDrive className="w-3 h-3 text-purple-400 ml-1" />
                  {systemStats ? `${Math.round(systemStats.ram_percent)}%` : "--"}
                </span>
                <span className="text-emerald-300/90">
                  {routingMode} · ₹{spent.toFixed(0)}/{budgetPct.toFixed(0)}%
                </span>
              </div>
            </div>
          )}
        </div>

        {onCollapse && (
          <button
            type="button"
            onClick={onCollapse}
            aria-label="Collapse to floating orb"
            className="p-1 rounded-lg hover:bg-white/10 text-slate-400 hover:text-cyan-300 transition-colors cursor-pointer"
          >
            <Minimize2 className="w-3.5 h-3.5" />
          </button>
        )}
      </div>
    </header>
  );
}
