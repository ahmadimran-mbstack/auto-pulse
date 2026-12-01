"use client";

import * as React from "react";
import { ImageIcon } from "lucide-react";
import { cn } from "@/lib/utils";
import { useCountUp } from "./use-count-up";

export const SHOW_IMAGE_ACCURACY = true;

// TODO: Replace placeholder static values once backend image-to-topic accuracy metrics are available.
const IMAGE_ACCURACY_PLACEHOLDER = {
  scorePercent: 92,
  caption: "Image to topic match",
  detail: "Static preview metric",
} as const;

export function ImageAccuracyCard() {
  const animatedScore = useCountUp(IMAGE_ACCURACY_PLACEHOLDER.scorePercent, 650);
  const [barMounted, setBarMounted] = React.useState(false);

  React.useEffect(() => {
    const id = window.requestAnimationFrame(() => setBarMounted(true));
    return () => window.cancelAnimationFrame(id);
  }, []);

  if (!SHOW_IMAGE_ACCURACY) {
    return null;
  }

  return (
    <div
      data-slot="card"
      className="rounded-xl border border-card-border bg-card p-4 h-full flex flex-col justify-between gap-3 transition-all duration-200 hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-sm"
    >
      <div className="flex items-start justify-between gap-3">
        <span className="text-xs font-medium text-muted-foreground">
          Image accuracy
        </span>
        <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-status-info-bg text-status-info-fg border border-status-info-border">
          <ImageIcon className="size-4" strokeWidth={1.75} aria-hidden="true" />
        </div>
      </div>

      <div className="space-y-2">
        <div className="text-2xl font-semibold tracking-tight text-foreground tabular-nums">
          {animatedScore}%
        </div>

        <div
          role="progressbar"
          aria-valuenow={IMAGE_ACCURACY_PLACEHOLDER.scorePercent}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label="Image accuracy"
          className="h-1.5 w-full overflow-hidden rounded-full bg-muted"
        >
          <div
            className={cn(
              "h-full rounded-full bg-status-info-fg transition-[width] duration-700 ease-out motion-reduce:transition-none"
            )}
            style={{
              width: barMounted ? `${IMAGE_ACCURACY_PLACEHOLDER.scorePercent}%` : "0%",
            }}
          />
        </div>
      </div>

      <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
        <span>{IMAGE_ACCURACY_PLACEHOLDER.caption}</span>
        <span className="text-[11px] opacity-80">{IMAGE_ACCURACY_PLACEHOLDER.detail}</span>
      </div>
    </div>
  );
}
