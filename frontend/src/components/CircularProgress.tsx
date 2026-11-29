import { cn } from "@/lib/utils";

interface CircularProgressProps {
  value: number;
  size?: number;
  strokeWidth?: number;
  tone?: "default" | "ready" | "needs_review" | "blocked";
  showLabel?: boolean;
  className?: string;
}

export function CircularProgress({
  value,
  size = 44,
  strokeWidth = 3.5,
  tone = "default",
  showLabel = true,
  className,
}: CircularProgressProps) {
  const clamped = Math.max(0, Math.min(100, Math.round(value || 0)));
  const r = (size - strokeWidth) / 2;
  const c = 2 * Math.PI * r;
  const offset = c - (clamped / 100) * c;

  const strokeColor =
    tone === "ready"
      ? "stroke-success"
      : tone === "needs_review"
        ? "stroke-warning"
        : tone === "blocked"
          ? "stroke-destructive"
          : "stroke-primary";

  const textColor =
    tone === "ready"
      ? "text-success-fg"
      : tone === "needs_review"
        ? "text-warning-fg"
        : tone === "blocked"
          ? "text-danger-fg"
          : "text-foreground";

  return (
    <div
      className={cn("relative inline-flex shrink-0 items-center justify-center", className)}
      style={{ width: size, height: size }}
      role="progressbar"
      aria-valuenow={clamped}
      aria-valuemin={0}
      aria-valuemax={100}
    >
      <svg width={size} height={size} className="-rotate-90">
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          strokeWidth={strokeWidth}
          className="stroke-border"
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          strokeWidth={strokeWidth}
          strokeLinecap="round"
          strokeDasharray={c}
          strokeDashoffset={offset}
          className={cn("transition-[stroke-dashoffset] duration-500 ease-out", strokeColor)}
        />
      </svg>
      {showLabel && (
        <span
          className={cn(
            "absolute font-mono font-semibold tabular-nums leading-none",
            size >= 48 ? "text-xs" : "text-[10px]",
            textColor
          )}
        >
          {clamped}%
        </span>
      )}
    </div>
  );
}
