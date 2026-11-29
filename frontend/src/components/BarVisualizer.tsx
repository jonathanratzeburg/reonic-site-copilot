import { useEffect, useRef, useState } from "react";
import type { OrbMode } from "@/lib/types";
import { cn } from "@/lib/utils";

interface BarVisualizerProps {
  mode: OrbMode;
  analyser?: AnalyserNode | null;
  barCount?: number;
  className?: string;
}

const IDLE_PATTERN = [0.28, 0.52, 0.72, 0.44, 0.3];

export function BarVisualizer({
  mode,
  analyser,
  barCount = 5,
  className,
}: BarVisualizerProps) {
  const [levels, setLevels] = useState<number[]>(IDLE_PATTERN.slice(0, barCount));
  const rafRef = useRef<number | null>(null);

  useEffect(() => {
    if (mode === "idle" || mode === "muted") {
      setLevels(
        mode === "muted"
          ? Array.from({ length: barCount }, () => 0.2)
          : IDLE_PATTERN.slice(0, barCount)
      );
      return;
    }

    const freqBuf = analyser ? new Uint8Array(analyser.frequencyBinCount) : null;
    let active = true;

    const tick = (now: number) => {
      if (!active) return;
      const t = now * 0.001;

      if (analyser && freqBuf && mode === "speaking") {
        analyser.getByteFrequencyData(freqBuf);
        const step = Math.max(1, Math.floor(freqBuf.length / (barCount * 3)));
        const next: number[] = [];
        let energy = 0;
        for (let i = 0; i < barCount; i++) {
          const val = freqBuf[Math.min(freqBuf.length - 1, (i + 1) * step)] / 255;
          energy += val;
          next.push(Math.max(0.22, Math.min(1, val * 1.45)));
        }
        if (energy > 0.05) {
          setLevels(next);
          rafRef.current = requestAnimationFrame(tick);
          return;
        }
      }

      const next: number[] = [];
      for (let i = 0; i < barCount; i++) {
        const phase = i * 0.9;
        if (mode === "connecting") {
          const wave = 0.25 + 0.55 * Math.abs(Math.sin(t * 3.2 - i * 0.55));
          next.push(wave);
        } else if (mode === "listening") {
          const wave = 0.28 + 0.32 * Math.sin(t * 2.4 + phase);
          next.push(Math.max(0.2, wave));
        } else if (mode === "speaking" || mode === "user") {
          const fast = 0.35 + 0.62 * Math.abs(Math.sin(t * 7.5 + phase) * Math.cos(t * 3.1 + i));
          next.push(Math.max(0.22, Math.min(1, fast)));
        } else {
          next.push(IDLE_PATTERN[i % IDLE_PATTERN.length]);
        }
      }
      setLevels(next);
      rafRef.current = requestAnimationFrame(tick);
    };

    rafRef.current = requestAnimationFrame(tick);
    return () => {
      active = false;
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    };
  }, [mode, analyser, barCount]);

  const containerTone =
    mode === "speaking"
      ? "bg-primary border-primary shadow-[0_0_0_4px_rgba(23,23,23,0.12)]"
      : mode === "listening"
        ? "bg-success-bg border-success-border"
        : mode === "user"
          ? "bg-info-bg border-info-border"
          : mode === "muted"
            ? "bg-danger-bg border-danger-border"
            : mode === "connecting"
              ? "bg-secondary border-primary/60"
              : "bg-secondary border-border";

  const barTone =
    mode === "speaking"
      ? "bg-primary-foreground"
      : mode === "listening"
        ? "bg-success"
        : mode === "user"
          ? "bg-info"
          : mode === "muted"
            ? "bg-danger-fg"
            : "bg-muted-foreground";

  return (
    <div
      id="voiceOrb"
      title="Voice agent"
      className={cn(
        "kyc-orb inline-flex h-10 w-10 shrink-0 items-center justify-center gap-[2.5px] rounded-full border transition-all duration-200",
        containerTone,
        mode !== "idle" && mode,
        className
      )}
    >
      {levels.map((lvl, idx) => (
        <span
          key={idx}
          className={cn("w-[2.5px] rounded-full transition-[height] duration-75", barTone)}
          style={{ height: `${Math.round(5 + lvl * 15)}px` }}
        />
      ))}
    </div>
  );
}
