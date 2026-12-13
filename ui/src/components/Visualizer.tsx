import { useEffect, useRef } from "react";
import type { AssistantState } from "../types";

interface VisualizerProps {
  state: AssistantState;
  frequencyData: number[];
}

const STATE_COLORS: Record<
  AssistantState,
  { primary: string; secondary: string; label: string }
> = {
  idle: { primary: "#00d4ff", secondary: "#a855f7", label: "STANDBY" },
  listening: { primary: "#00d4ff", secondary: "#10b981", label: "LISTENING" },
  thinking: { primary: "#f59e0b", secondary: "#a855f7", label: "THINKING" },
  speaking: { primary: "#10b981", secondary: "#00d4ff", label: "SPEAKING" },
  live: { primary: "#e879f9", secondary: "#00d4ff", label: "LIVE" },
};

export function Visualizer({ state, frequencyData }: VisualizerProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const stateRef = useRef(state);
  const freqRef = useRef(frequencyData);

  stateRef.current = state;
  freqRef.current = frequencyData;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let rafId = 0;
    const start = performance.now();

    const render = (now: number) => {
      const t = (now - start) * 0.001;
      const dpr = window.devicePixelRatio || 1;
      const width = canvas.clientWidth;
      const height = canvas.clientHeight;
      if (canvas.width !== width * dpr || canvas.height !== height * dpr) {
        canvas.width = width * dpr;
        canvas.height = height * dpr;
      }

      ctx.save();
      ctx.scale(dpr, dpr);
      ctx.clearRect(0, 0, width, height);

      const cx = width / 2;
      const cy = height / 2;
      const currentState = stateRef.current;
      const palette = STATE_COLORS[currentState];
      const freqs = freqRef.current;
      const avgEnergy =
        freqs.reduce((acc, v) => acc + v, 0) / Math.max(freqs.length, 1);

      const baseRadius = Math.min(width, height) * 0.24;
      const pulse =
        currentState === "idle"
          ? Math.sin(t * 1.5) * 4
          : avgEnergy * 24;
      const coreRadius = baseRadius + pulse;

      // Ambient outer glow
      const glow = ctx.createRadialGradient(
        cx,
        cy,
        coreRadius * 0.3,
        cx,
        cy,
        coreRadius * 2.2
      );
      glow.addColorStop(0, `${palette.primary}44`);
      glow.addColorStop(0.5, `${palette.secondary}1a`);
      glow.addColorStop(1, "rgba(10, 10, 15, 0)");
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(cx, cy, coreRadius * 2.2, 0, Math.PI * 2);
      ctx.fill();

      // Frequency ring bars
      const barCount = freqs.length;
      for (let i = 0; i < barCount; i++) {
        const angle = (i / barCount) * Math.PI * 2 + t * (currentState === "thinking" ? 1.4 : 0.3);
        const amp = freqs[i] ?? 0.1;
        const inner = coreRadius + 6;
        const outer = inner + 6 + amp * 28;

        ctx.strokeStyle = i % 2 === 0 ? palette.primary : palette.secondary;
        ctx.lineWidth = 2.5;
        ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(cx + Math.cos(angle) * inner, cy + Math.sin(angle) * inner);
        ctx.lineTo(cx + Math.cos(angle) * outer, cy + Math.sin(angle) * outer);
        ctx.stroke();
      }

      // Orbiting particles for thinking/listening
      const particleCount = currentState === "thinking" ? 8 : 4;
      for (let p = 0; p < particleCount; p++) {
        const speed = currentState === "thinking" ? 2.2 : 0.7;
        const angle = t * speed + (p * Math.PI * 2) / particleCount;
        const orbitR = coreRadius + 24 + Math.sin(t * 2 + p) * 5;
        const px = cx + Math.cos(angle) * orbitR;
        const py = cy + Math.sin(angle) * orbitR;

        ctx.fillStyle = p % 2 === 0 ? palette.primary : palette.secondary;
        ctx.beginPath();
        ctx.arc(px, py, currentState === "thinking" ? 3 : 2, 0, Math.PI * 2);
        ctx.fill();
      }

      // Core orb
      const coreGrad = ctx.createRadialGradient(
        cx - coreRadius * 0.25,
        cy - coreRadius * 0.25,
        4,
        cx,
        cy,
        coreRadius
      );
      coreGrad.addColorStop(0, "#ffffffcc");
      coreGrad.addColorStop(0.35, palette.primary);
      coreGrad.addColorStop(1, palette.secondary);

      ctx.fillStyle = coreGrad;
      ctx.beginPath();
      ctx.arc(cx, cy, coreRadius, 0, Math.PI * 2);
      ctx.fill();

      ctx.restore();
      rafId = requestAnimationFrame(render);
    };

    rafId = requestAnimationFrame(render);
    return () => cancelAnimationFrame(rafId);
  }, []);

  const meta = STATE_COLORS[state];

  return (
    <div className="relative flex flex-col items-center justify-center py-3 select-none">
      <canvas ref={canvasRef} className="w-56 h-56" />
      <span
        className="mt-1 text-[11px] tracking-[0.25em] font-semibold uppercase transition-colors duration-300"
        style={{
          fontFamily: "var(--font-heading)",
          color: meta.primary,
        }}
      >
        {meta.label}
      </span>
    </div>
  );
}
