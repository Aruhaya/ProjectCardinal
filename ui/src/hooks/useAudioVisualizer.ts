import { useEffect, useRef, useState } from "react";
import type { AssistantState } from "../types";

export function useAudioVisualizer(assistantState: AssistantState, backendLevel = 0) {
  const [frequencyData, setFrequencyData] = useState<number[]>(
    () => new Array(32).fill(0)
  );
  const levelRef = useRef(backendLevel);
  levelRef.current = backendLevel;
  const rafRef = useRef<number | null>(null);

  useEffect(() => {
    const tick = (time: number) => {
      const t = time * 0.003;
      const lvl = levelRef.current;
      const next = Array.from({ length: 32 }, (_, i) => {
        if (assistantState === "idle") {
          return 0.08 + 0.06 * Math.sin(t * 0.8 + i * 0.25);
        }
        if (assistantState === "listening") {
          const base = lvl > 0.02 ? lvl : 0.18;
          return Math.min(1.0, base * (0.65 + 0.55 * Math.abs(Math.sin(t * 2.6 + i * 0.4))));
        }
        if (assistantState === "thinking") {
          return 0.2 + 0.3 * Math.sin(t * 3.0 - i * 0.45) ** 2;
        }
        // speaking
        const spBase = lvl > 0.02 ? lvl : 0.35;
        return Math.min(1.0, spBase * (0.7 + 0.5 * Math.abs(Math.sin(t * 3.5 + i * 0.35))));
      });
      setFrequencyData(next);
      rafRef.current = requestAnimationFrame(tick);
    };

    rafRef.current = requestAnimationFrame(tick);
    return () => {
      if (rafRef.current) cancelAnimationFrame(rafRef.current);
    };
  }, [assistantState]);

  return { frequencyData, micActive: backendLevel > 0.02 };
}
