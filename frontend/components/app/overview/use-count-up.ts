"use client";

import * as React from "react";

export function useCountUp(target: number, durationMs = 600): number {
  const [value, setValue] = React.useState(target);

  React.useEffect(() => {
    if (typeof window === "undefined") return;
    let rafId = 0;
    const prefersReduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (prefersReduced) {
      rafId = window.requestAnimationFrame(() => setValue(target));
      return () => window.cancelAnimationFrame(rafId);
    }

    const start = performance.now();
    const from = 0;

    const tick = (now: number) => {
      const elapsed = now - start;
      const progress = Math.min(elapsed / durationMs, 1);
      // Ease-out cubic
      const eased = 1 - Math.pow(1 - progress, 3);
      setValue(Math.round(from + (target - from) * eased));
      if (progress < 1) {
        rafId = window.requestAnimationFrame(tick);
      }
    };

    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [target, durationMs]);

  return value;
}
