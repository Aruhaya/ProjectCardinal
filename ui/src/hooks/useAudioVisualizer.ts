import { useEffect, useRef, useState } from "react";
import type { AssistantState } from "../types";

export function useAudioVisualizer(assistantState: AssistantState) {
  const [frequencyData, setFrequencyData] = useState<number[]>(
    () => new Array(32).fill(0)
  );
  const [micActive, setMicActive] = useState(false);

  const audioCtxRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const rafRef = useRef<number | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function startMic() {
      if (assistantState !== "listening") {
        // Stop mic when not listening
        if (streamRef.current) {
          streamRef.current.getTracks().forEach((t) => t.stop());
          streamRef.current = null;
        }
        setMicActive(false);
        return;
      }

      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        if (cancelled) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }
        streamRef.current = stream;
        const ctx = audioCtxRef.current ?? new AudioContext();
        audioCtxRef.current = ctx;
        const source = ctx.createMediaStreamSource(stream);
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 64;
        source.connect(analyser);
        analyserRef.current = analyser;
        setMicActive(true);
      } catch {
        // Mic permission denied or unavailable — fall back to synthetic animation
        setMicActive(false);
      }
    }

    startMic();

    return () => {
      cancelled = true;
    };
  }, [assistantState]);

  useEffect(() => {
    const bins = new Uint8Array(32);

    const tick = (time: number) => {
      if (micActive && analyserRef.current) {
        analyserRef.current.getByteFrequencyData(bins);
        setFrequencyData(Array.from(bins, (v) => v / 255));
      } else {
        // Synthetic state-reactive waveform
        const t = time * 0.003;
        const next = Array.from({ length: 32 }, (_, i) => {
          if (assistantState === "idle") {
            return 0.08 + 0.06 * Math.sin(t * 0.8 + i * 0.25);
          }
          if (assistantState === "listening") {
            return 0.25 + 0.35 * Math.abs(Math.sin(t * 2.2 + i * 0.4));
          }
          if (assistantState === "thinking") {
            return 0.2 + 0.3 * Math.sin(t * 3.0 - i * 0.45) ** 2;
          }
          // speaking
          return 0.3 + 0.5 * Math.abs(Math.sin(t * 3.5 + i * 0.35));
        });
        setFrequencyData(next);
      }
      rafRef.current = requestAnimationFrame(tick);
    };

    rafRef.current = requestAnimationFrame(tick);
    return () => {
      if (rafRef.current) cancelAnimationFrame(rafRef.current);
    };
  }, [assistantState, micActive]);

  return { frequencyData, micActive };
}
