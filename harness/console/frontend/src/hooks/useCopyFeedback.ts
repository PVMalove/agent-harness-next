/* Shared clipboard copy feedback hook with automatic timeout cleanup on unmount. */
import { useEffect, useRef, useState } from "react";

export type CopyFeedbackState = "idle" | "copied" | "manual";

export function useCopyFeedback(
  text: string,
  options?: { resetMs?: number; onManualFallback?: () => void },
) {
  const resetMs = options?.resetMs ?? 1500;
  const [state, setState] = useState<CopyFeedbackState>("idle");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );

  const settle = (next: "copied" | "manual") => {
    setState(next);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setState("idle"), resetMs);
  };

  const manual = () => {
    settle("manual");
    options?.onManualFallback?.();
  };

  const copy = () => {
    if (!navigator.clipboard) return manual();
    navigator.clipboard.writeText(text).then(() => settle("copied"), manual);
  };

  return { state, copy };
}
