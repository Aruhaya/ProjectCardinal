import { useEffect, useRef, useState } from "react";

export interface AudioInputDevice {
  index: number;
  name: string;
  display_name?: string;
  channels: number;
  default_samplerate: number;
  hostapi: string;
  short_hostapi?: string;
  is_virtual: boolean;
}

interface VoiceSettingsPopoverProps {
  open: boolean;
  onClose: () => void;
  apiBase: string;
  voices: string[];
  selectedVoice: string;
  speed: number;
  onSelectVoice: (voice: string) => void;
  onChangeSpeed: (speed: number) => void;
  onTestVoice: () => void;
}

export function VoiceSettingsPopover({
  open,
  onClose,
  apiBase,
  voices,
  selectedVoice,
  speed,
  onSelectVoice,
  onChangeSpeed,
  onTestVoice,
}: VoiceSettingsPopoverProps) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [devices, setDevices] = useState<AudioInputDevice[]>([]);
  const [activeMicIndex, setActiveMicIndex] = useState<number | "">("");
  const [wakeEnabled, setWakeEnabled] = useState<boolean>(true);
  const [lastWakeHeard, setLastWakeHeard] = useState<string>("");
  const [micTesting, setMicTesting] = useState<boolean>(false);
  const [micTestResult, setMicTestResult] = useState<{
    ok: boolean;
    peak: number;
    warning?: string;
    error?: string;
  } | null>(null);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    fetch(`${apiBase}/api/audio/devices`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!data || cancelled) return;
        if (Array.isArray(data.devices)) setDevices(data.devices);
        if (data.active_index !== null && data.active_index !== undefined) {
          setActiveMicIndex(Number(data.active_index));
        }
        if (typeof data.wake_word_enabled === "boolean") {
          setWakeEnabled(data.wake_word_enabled);
        }
        if (typeof data.last_wake_heard === "string") {
          setLastWakeHeard(data.last_wake_heard);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [open, apiBase]);

  useEffect(() => {
    if (!open) return;
    const handlePointerDown = (e: MouseEvent) => {
      const target = e.target as HTMLElement | null;
      if (target?.closest("[data-voice-toggle='true']")) return;
      if (ref.current && !ref.current.contains(target)) {
        onClose();
      }
    };
    document.addEventListener("mousedown", handlePointerDown);
    return () => document.removeEventListener("mousedown", handlePointerDown);
  }, [open, onClose]);

  const handleSelectMic = async (rawVal: string) => {
    const idx = rawVal === "" ? null : Number(rawVal);
    setActiveMicIndex(idx ?? "");
    try {
      await fetch(`${apiBase}/api/audio/input_device`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ device_index: idx }),
      });
    } catch {
      // Ignore network errors
    }
  };

  const handleToggleWakeWord = async () => {
    const next = !wakeEnabled;
    setWakeEnabled(next);
    try {
      await fetch(`${apiBase}/api/audio/wake_word`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: next }),
      });
    } catch {
      // Ignore network errors
    }
  };

  const handleTestMic = async () => {
    setMicTesting(true);
    setMicTestResult(null);
    try {
      const res = await fetch(`${apiBase}/api/audio/test_mic`, { method: "POST" });
      const data = await res.json();
      setMicTestResult({
        ok: Boolean(data.ok),
        peak: Number(data.peak || 0),
        warning: data.warning,
        error: data.error,
      });
    } catch (err) {
      setMicTestResult({
        ok: false,
        peak: 0,
        error: err instanceof Error ? err.message : "Mic test failed",
      });
    } finally {
      setMicTesting(false);
    }
  };

  if (!open) return null;

  const peakPct = Math.min(100, Math.round((micTestResult?.peak || 0) * 300));

  return (
    <div
      ref={ref}
      className="no-drag pointer-events-auto absolute right-3 top-12 z-[9999] w-72 rounded-xl bg-[#0e101c] border border-cyan-400/25 shadow-[0_12px_40px_rgba(0,0,0,0.75)] p-3.5 space-y-3 text-xs"
      style={{ WebkitAppRegion: "no-drag" } as React.CSSProperties}
    >
      <div className="flex items-center justify-between text-slate-100 font-semibold">
        <span style={{ fontFamily: "var(--font-heading)" }} className="text-[11px] tracking-wider">
          VOICE SETTINGS
        </span>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close voice settings"
          className="px-1.5 py-0.5 rounded hover:bg-white/10 text-slate-400 hover:text-slate-100 cursor-pointer"
        >
          ✕
        </button>
      </div>

      <div className="space-y-1">
        <label className="text-[11px] text-slate-400 block">Kokoro Voice</label>
        <select
          value={selectedVoice}
          onChange={(e) => onSelectVoice(e.target.value)}
          className="w-full bg-[#16192b] border border-white/15 rounded-lg px-2 py-1.5 text-slate-100 focus:outline-none focus:border-cyan-400/60 cursor-pointer"
        >
          {voices.map((v) => (
            <option key={v} value={v}>
              {v}
            </option>
          ))}
        </select>
      </div>

      <div className="space-y-1">
        <div className="flex justify-between text-[11px] text-slate-400">
          <span>Speed</span>
          <span className="text-cyan-300">{speed.toFixed(2)}x</span>
        </div>
        <input
          type="range"
          min={0.85}
          max={1.25}
          step={0.05}
          value={speed}
          onChange={(e) => onChangeSpeed(Number(e.target.value))}
          className="w-full accent-cyan-400 cursor-pointer"
        />
      </div>

      <div className="space-y-1 pt-1 border-t border-white/10">
        <label className="text-[11px] text-slate-400 block">Microphone</label>
        <select
          value={activeMicIndex}
          onChange={(e) => handleSelectMic(e.target.value)}
          className="w-full bg-[#16192b] border border-white/15 rounded-lg px-2 py-1.5 text-slate-100 focus:outline-none focus:border-cyan-400/60 cursor-pointer"
        >
          {devices.length === 0 && <option value="">System Default</option>}
          {devices.map((d) => (
            <option key={d.index} value={d.index}>
              {d.display_name || `${d.name} [${d.short_hostapi || d.hostapi}]`}
            </option>
          ))}
        </select>
      </div>

      <div className="flex items-center justify-between pt-0.5">
        <span className="text-[11px] text-slate-300">
          Wake Word (&lt;1–3 words&gt; Yui)
        </span>
        <button
          type="button"
          role="switch"
          aria-checked={wakeEnabled}
          onClick={handleToggleWakeWord}
          className={`relative inline-flex h-5 w-9 items-center rounded-full transition-colors cursor-pointer ${
            wakeEnabled ? "bg-cyan-500/80" : "bg-white/15"
          }`}
        >
          <span
            className={`inline-block h-3.5 w-3.5 transform rounded-full bg-white transition-transform ${
              wakeEnabled ? "translate-x-4" : "translate-x-1"
            }`}
          />
        </button>
      </div>

      {lastWakeHeard && (
        <div className="text-[10px] text-slate-400 truncate" title={lastWakeHeard}>
          Last heard: <span className="text-cyan-300">{lastWakeHeard}</span>
        </div>
      )}

      <div className="grid grid-cols-2 gap-2 pt-1">
        <button
          type="button"
          onClick={onTestVoice}
          className="py-1.5 rounded-lg bg-cyan-500/20 hover:bg-cyan-500/30 border border-cyan-400/40 text-cyan-200 font-medium transition-colors cursor-pointer"
        >
          Test Voice
        </button>
        <button
          type="button"
          onClick={handleTestMic}
          disabled={micTesting}
          className="py-1.5 rounded-lg bg-violet-500/20 hover:bg-violet-500/30 border border-violet-400/40 text-violet-200 font-medium transition-colors cursor-pointer disabled:opacity-50"
        >
          {micTesting ? "Testing (2s)..." : "Test Mic (2s)"}
        </button>
      </div>

      {micTestResult && (
        <div className="space-y-1 bg-[#16192b] rounded-lg p-2 border border-white/10">
          <div className="flex items-center justify-between text-[10px]">
            <span
              className={
                !micTestResult.ok
                  ? "text-rose-300 font-semibold"
                  : micTestResult.warning
                    ? "text-amber-300 font-semibold"
                    : "text-emerald-300 font-semibold"
              }
            >
              {!micTestResult.ok
                ? micTestResult.error || "Mic Error"
                : micTestResult.warning
                  ? micTestResult.warning
                  : `Mic OK (peak ${(micTestResult.peak * 100).toFixed(1)}%)`}
            </span>
          </div>
          <div className="w-full h-1.5 bg-white/10 rounded-full overflow-hidden">
            <div
              className={`h-full transition-all ${micTestResult.ok ? "bg-emerald-400" : "bg-rose-400"}`}
              style={{ width: `${peakPct}%` }}
            />
          </div>
        </div>
      )}
    </div>
  );
}
