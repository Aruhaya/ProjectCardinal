import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Hand, OctagonX, X } from "lucide-react";
import { StatusBar } from "./components/StatusBar";
import { VoiceSettingsPopover } from "./components/VoiceSettingsPopover";
import { QuickRoutinesDrawer, RoutinesStudio } from "./components/RoutinesStudio";
import { MemoryVault } from "./components/MemoryVault";
import { RemoteDiagnostics } from "./components/RemoteDiagnostics";
import { MobileCompanion } from "./components/MobileCompanion";
import { SummonPill } from "./components/SummonPill";
import { Visualizer } from "./components/Visualizer";
import { ChatPanel } from "./components/ChatPanel";
import { InputBar } from "./components/InputBar";
import { useWebSocket } from "./hooks/useWebSocket";
import { useAudioVisualizer } from "./hooks/useAudioVisualizer";

const API_BASE = "http://localhost:8321";

function isWebPageRoute(path: string): boolean {
  return (
    path === "/mobile" ||
    path.startsWith("/mobile/") ||
    path === "/remote" ||
    path === "/memory" ||
    path === "/routines"
  );
}

export default function App() {
  const [routePath, setRoutePath] = useState<string>(() =>
    typeof window !== "undefined" ? window.location.pathname : "/"
  );

  useEffect(() => {
    const onPopState = () => setRoutePath(window.location.pathname);
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  useEffect(() => {
    if (typeof document !== "undefined") {
      document.documentElement.classList.toggle("electron-overlay", !isWebPageRoute(routePath));
    }
  }, [routePath]);

  const navigate = (path: string) => {
    window.history.pushState({}, "", path);
    setRoutePath(path);
  };

  if (routePath === "/summon") {
    return <SummonPill />;
  }

  if (routePath === "/mobile" || routePath.startsWith("/mobile/")) {
    return <MobileCompanion />;
  }

  if (routePath === "/remote") {
    return (
      <RemoteDiagnostics
        onBackToChat={() => navigate("/")}
        onOpenMemoryVault={() => navigate("/memory")}
        onOpenRoutinesStudio={() => navigate("/routines")}
        onOpenMobilePreview={() => navigate("/mobile")}
      />
    );
  }

  if (routePath === "/routines") {
    return (
      <RoutinesStudio
        onBackToChat={() => navigate("/")}
        onOpenMemoryVault={() => navigate("/memory")}
        onOpenRemotePairing={() => navigate("/remote")}
      />
    );
  }

  if (routePath === "/memory") {
    return (
      <MemoryVault
        onBackToChat={() => navigate("/")}
        onOpenRoutinesStudio={() => navigate("/routines")}
        onOpenRemotePairing={() => navigate("/remote")}
      />
    );
  }

  return <DesktopOverlayApp onNavigate={navigate} />;
}

function DesktopOverlayApp({ onNavigate }: { onNavigate: (path: string) => void }) {
  const isElectron = Boolean(window.yuiOverlay?.isElectron);
  const [expanded, setExpanded] = useState<boolean>(!isElectron);
  const [voiceOpen, setVoiceOpen] = useState<boolean>(false);
  const [routinesDrawerOpen, setRoutinesDrawerOpen] = useState<boolean>(false);
  const [voices, setVoices] = useState<string[]>(["af_heart", "af_bella"]);
  const [selectedVoice, setSelectedVoice] = useState<string>("af_heart");
  const [speed, setSpeed] = useState<number>(1.05);
  const expandedRef = useRef<boolean>(expanded);
  expandedRef.current = expanded;
  const ghostHiddenPrevExpandedRef = useRef<boolean | null>(null);
  const captureHiddenPrevExpandedRef = useRef<boolean | null>(null);

  const {
    connectionStatus,
    assistantState,
    messages,
    systemStats,
    budget,
    routingMode,
    lastError,
    audioLevel,
    ttsMuted,
    focusGuardActive,
    focusGuardPaused,
    liveActive,
    liveScreenShare,
    dndEnabled,
    ghostHandsStatus,
    overlayCaptureHide,
    nightOwlCountdown,
    clearError,
    toggleTtsMute,
    toggleLive,
    toggleLiveScreen,
    toggleFocusGuard,
    toggleDnd,
    cancelNightOwl,
    stopGhostHands,
    startNewChat,
    sendMessage,
    sendUserText,
    respondToTool,
  } = useWebSocket();

  const { frequencyData } = useAudioVisualizer(assistantState, audioLevel);

  useEffect(() => {
    if (!window.yuiOverlay) return;
    const unsub = window.yuiOverlay.onToggleExpand(() => {
      setExpanded((prev) => !prev);
    });
    return unsub;
  }, []);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "l") {
        e.preventDefault();
        toggleLive();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    const unsubLive = window.yuiOverlay?.onToggleLive?.(() => toggleLive());
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      unsubLive?.();
    };
  }, [toggleLive]);

  useEffect(() => {
    if (!window.yuiOverlay) return;
    window.yuiOverlay.setIgnoreMouseEvents(!expanded);
    window.yuiOverlay.setExpandedBounds?.(expanded);
  }, [expanded]);

  const shouldHideForGhost = Boolean(ghostHandsStatus?.active && ghostHandsStatus?.hide_overlay);
  useEffect(() => {
    if (shouldHideForGhost) {
      if (ghostHiddenPrevExpandedRef.current === null) {
        ghostHiddenPrevExpandedRef.current = expandedRef.current;
      }
      setExpanded(false);
      window.yuiOverlay?.setGhostOverlayHidden?.(true);
    } else if (ghostHiddenPrevExpandedRef.current !== null) {
      const prev = ghostHiddenPrevExpandedRef.current;
      ghostHiddenPrevExpandedRef.current = null;
      window.yuiOverlay?.setGhostOverlayHidden?.(false);
      setExpanded(prev);
    }
  }, [shouldHideForGhost]);

  useEffect(() => {
    if (overlayCaptureHide) {
      if (captureHiddenPrevExpandedRef.current === null) {
        captureHiddenPrevExpandedRef.current = expandedRef.current;
      }
      setExpanded(false);
      window.yuiOverlay?.setGhostOverlayHidden?.(true);
    } else if (captureHiddenPrevExpandedRef.current !== null) {
      const prev = captureHiddenPrevExpandedRef.current;
      captureHiddenPrevExpandedRef.current = null;
      window.yuiOverlay?.setGhostOverlayHidden?.(false);
      setExpanded(prev);
    }
  }, [overlayCaptureHide]);

  useEffect(() => {
    if (!voiceOpen) return;
    fetch(`${API_BASE}/api/voices`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!data) return;
        if (Array.isArray(data.voices) && data.voices.length > 0) {
          setVoices(data.voices);
        }
        if (data.voice) setSelectedVoice(String(data.voice));
        if (data.speed) setSpeed(Number(data.speed));
      })
      .catch(() => {});
  }, [voiceOpen]);

  const applyVoice = async (nextVoice: string, nextSpeed: number, preview: boolean) => {
    try {
      await fetch(`${API_BASE}/api/voice`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ voice: nextVoice, speed: nextSpeed, preview }),
      });
    } catch {
      // Ignore if backend unavailable
    }
  };

  const handleToggleMic = () => {
    if (assistantState === "listening") {
      sendMessage("mic_stop");
    } else {
      sendMessage("mic_start");
    }
  };

  const handleOpenRoutinesStudio = () => {
    if (isElectron) {
      fetch(`${API_BASE}/api/routines/open-studio`, { method: "POST" }).catch(() => {});
      return;
    }
    onNavigate("/routines");
  };

  const handleOpenMemoryVault = () => {
    if (isElectron) {
      fetch(`${API_BASE}/api/memory/open-vault`, { method: "POST" }).catch(() => {});
      return;
    }
    onNavigate("/memory");
  };

  const handleOpenRemotePairing = () => {
    if (isElectron) {
      fetch(`${API_BASE}/api/remote/open-pairing`, { method: "POST" }).catch(() => {});
      return;
    }
    onNavigate("/remote");
  };

  if (overlayCaptureHide) {
    return null;
  }

  // Floating Orb Mode (compact bottom-right click-through overlay)
  if (!expanded) {
    if (ghostHandsStatus?.active) {
      return (
        <div className="w-full h-screen flex items-end justify-end p-4 pointer-events-none select-none bg-transparent">
          <div className="pointer-events-none inline-flex items-center gap-2 px-3.5 py-2 rounded-full bg-[#0e101c]/92 border border-rose-400/50 text-xs text-rose-200 shadow-[0_0_24px_rgba(244,63,94,0.3)]">
            <Hand className="w-3.5 h-3.5 text-rose-300 animate-pulse shrink-0" />
            <span style={{ fontFamily: "var(--font-heading)" }}>
              ESC to Stop ({ghostHandsStatus.step}/{ghostHandsStatus.max_steps})
            </span>
          </div>
        </div>
      );
    }
    return (
      <div className="w-full h-screen flex items-end justify-end p-4 pointer-events-none select-none bg-transparent">
        <button
          type="button"
          onClick={() => {
            if (liveActive) {
              toggleLive();
            } else {
              setExpanded(true);
            }
          }}
          onMouseEnter={() => window.yuiOverlay?.setIgnoreMouseEvents(false)}
          onMouseLeave={() => window.yuiOverlay?.setIgnoreMouseEvents(true)}
          aria-label={liveActive ? "Stop Live Co-Pilot" : "Open Project Yui"}
          className={`pointer-events-auto group relative flex items-center justify-center w-24 h-24 rounded-full bg-[#0d0d16]/80 backdrop-blur-xl border hover:scale-105 transition-transform cursor-pointer ${
            liveActive
              ? "border-fuchsia-400/60 shadow-[0_0_34px_rgba(232,121,249,0.45)]"
              : "border-cyan-400/30 shadow-[0_0_30px_rgba(0,212,255,0.25)]"
          }`}
        >
          <div className="scale-[0.42] pointer-events-none">
            <Visualizer state={assistantState} frequencyData={frequencyData} />
          </div>
          {messages.some((m) => m.toolConfirmation?.status === "pending") && (
            <span className="absolute top-1.5 right-1.5 w-3 h-3 rounded-full bg-amber-400 animate-ping" />
          )}
        </button>
      </div>
    );
  }

  return (
    <div
      className={`h-screen w-full flex items-center justify-center ${
        isElectron ? "bg-transparent p-2" : "bg-[#0a0a0f] p-0 sm:p-4"
      }`}
    >
      <div
        onMouseEnter={() => window.yuiOverlay?.setIgnoreMouseEvents(false)}
        className="relative w-full sm:max-w-[440px] h-full sm:h-[740px] sm:max-h-[96vh] flex flex-col bg-[#11111d]/95 backdrop-blur-2xl rounded-2xl border border-white/10 shadow-[0_0_50px_rgba(0,212,255,0.12)] overflow-hidden"
      >
        <StatusBar
          systemStats={systemStats}
          budget={budget}
          routingMode={routingMode}
          ttsMuted={ttsMuted}
          voiceOpen={voiceOpen}
          routinesDrawerOpen={routinesDrawerOpen}
          focusGuardActive={focusGuardActive}
          focusGuardPaused={focusGuardPaused}
          liveActive={liveActive}
          liveScreenShare={liveScreenShare}
          onToggleMute={toggleTtsMute}
          onToggleVoiceSettings={() => {
            setRoutinesDrawerOpen(false);
            setVoiceOpen((prev) => !prev);
          }}
          onToggleRoutinesDrawer={() => {
            setVoiceOpen(false);
            setRoutinesDrawerOpen((prev) => !prev);
          }}
          onOpenRoutinesStudio={handleOpenRoutinesStudio}
          onOpenMemoryVault={handleOpenMemoryVault}
          onOpenRemotePairing={handleOpenRemotePairing}
          dndEnabled={dndEnabled}
          onToggleDnd={toggleDnd}
          onToggleFocusGuard={toggleFocusGuard}
          onToggleLive={toggleLive}
          onToggleLiveScreen={toggleLiveScreen}
          onNewChat={startNewChat}
          onCollapse={() => setExpanded(false)}
        />

        <QuickRoutinesDrawer
          open={routinesDrawerOpen}
          onClose={() => setRoutinesDrawerOpen(false)}
          onOpenStudio={() => {
            setRoutinesDrawerOpen(false);
            handleOpenRoutinesStudio();
          }}
        />

        <VoiceSettingsPopover
          open={voiceOpen}
          onClose={() => setVoiceOpen(false)}
          apiBase={API_BASE}
          voices={voices}
          selectedVoice={selectedVoice}
          speed={speed}
          onSelectVoice={(v) => {
            setSelectedVoice(v);
            applyVoice(v, speed, false);
          }}
          onChangeSpeed={(sp) => {
            setSpeed(sp);
            applyVoice(selectedVoice, sp, false);
          }}
          onTestVoice={() => applyVoice(selectedVoice, speed, true)}
        />

        {nightOwlCountdown?.active && (
          <div className="relative z-10 px-3 py-2 bg-purple-500/18 border-b border-purple-400/35 flex items-center justify-between gap-2 text-xs text-purple-100">
            <span className="truncate font-medium">
              {nightOwlCountdown.message}
            </span>
            <button
              type="button"
              onClick={cancelNightOwl}
              className="px-2.5 py-0.5 rounded-full bg-purple-400/25 hover:bg-purple-400/40 border border-purple-300/45 text-[10px] font-bold text-purple-100 shrink-0 cursor-pointer"
            >
              Cancel
            </button>
          </div>
        )}

        {ghostHandsStatus?.active && (
          <div className="relative z-10 px-3 py-2 bg-rose-400/15 border-b border-rose-300/35 flex items-center justify-between gap-2 text-xs text-rose-100">
            <div className="flex items-center gap-2 min-w-0">
              <Hand className="w-3.5 h-3.5 text-rose-300 animate-pulse shrink-0" />
              <span className="truncate font-medium">
                Ghost Hands Step {ghostHandsStatus.step}/{ghostHandsStatus.max_steps} — Press ESC to Stop
              </span>
            </div>
            <button
              type="button"
              onClick={stopGhostHands}
              className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-rose-500/30 hover:bg-rose-500/45 border border-rose-300/50 text-[10px] font-bold text-rose-100 shrink-0 cursor-pointer"
            >
              <OctagonX className="w-3 h-3" />
              <span>Stop</span>
            </button>
          </div>
        )}

        {lastError && (
          <div className="relative z-10 px-3 py-2 bg-rose-500/15 border-b border-rose-500/30 flex items-center justify-between gap-2 text-xs text-rose-200">
            <div className="flex items-center gap-2 min-w-0">
              <AlertTriangle className="w-3.5 h-3.5 text-rose-400 shrink-0" />
              <span className="truncate">{lastError}</span>
            </div>
            <button
              type="button"
              onClick={clearError}
              className="p-0.5 rounded hover:bg-white/10 text-rose-300 cursor-pointer"
              aria-label="Dismiss error"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        <div className="relative z-0 border-b border-white/5 bg-gradient-to-b from-[#0a0a12]/90 to-[#11111d]/90">
          <Visualizer state={assistantState} frequencyData={frequencyData} />
        </div>

        <ChatPanel
          messages={messages}
          onToolRespond={respondToTool}
        />

        <InputBar
          connectionStatus={connectionStatus}
          assistantState={assistantState}
          onSend={sendUserText}
          onToggleMic={handleToggleMic}
        />
      </div>
    </div>
  );
}
