"use client";

import * as React from "react";
import Link from "next/link";
import { Briefcase, RefreshCw } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { BusinessCompletenessResult } from "./business-completeness";
import { useCountUp } from "./use-count-up";

interface BusinessScoreCardProps {
  completeness: BusinessCompletenessResult;
  isLoading?: boolean;
  isError?: boolean;
  onRetry?: () => void;
}

export function BusinessScoreCard({
  completeness,
  isLoading,
  isError,
  onRetry,
}: BusinessScoreCardProps) {
  const animatedScore = useCountUp(completeness.score, 650);
  const [barMounted, setBarMounted] = React.useState(false);

  React.useEffect(() => {
    const id = window.requestAnimationFrame(() => setBarMounted(true));
    return () => window.cancelAnimationFrame(id);
  }, []);

  if (isLoading) {
    return (
      <div className="rounded-xl border border-card-border bg-card p-4 h-full flex flex-col justify-between space-y-3">
        <div className="flex items-start justify-between">
          <Skeleton className="h-4 w-28" />
          <Skeleton className="size-9 rounded-lg" />
        </div>
        <div className="space-y-2">
          <Skeleton className="h-8 w-24" />
          <Skeleton className="h-1.5 w-full rounded-full" />
        </div>
        <div className="flex items-center justify-between">
          <Skeleton className="h-3.5 w-40" />
          <Skeleton className="h-3.5 w-12" />
        </div>
      </div>
    );
  }

  const barColor =
    completeness.score >= 80
      ? "bg-status-success-fg"
      : completeness.score >= 40
      ? "bg-status-warning-fg"
      : "bg-status-danger-fg";

  return (
    <div
      data-slot="card"
      className="rounded-xl border border-card-border bg-card p-4 h-full flex flex-col justify-between gap-3 transition-all duration-200 hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-sm"
    >
      <div className="flex items-start justify-between gap-3">
        <span className="text-xs font-medium text-muted-foreground">
          Business info score
        </span>
        <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-status-violet-bg text-status-violet-fg border border-status-violet-border">
          <Briefcase className="size-4" strokeWidth={1.75} aria-hidden="true" />
        </div>
      </div>

      <div className="space-y-2">
        <div className="flex items-baseline gap-1.5">
          <span className="text-2xl font-semibold tracking-tight text-foreground tabular-nums">
            {animatedScore}
          </span>
          <span className="text-sm font-medium text-muted-foreground tabular-nums">
            / 100
          </span>
        </div>

        <div
          role="progressbar"
          aria-valuenow={completeness.score}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label="Business info completeness"
          className="h-1.5 w-full overflow-hidden rounded-full bg-muted"
        >
          <div
            className={cn(
              "h-full rounded-full transition-[width] duration-700 ease-out motion-reduce:transition-none",
              barColor
            )}
            style={{ width: barMounted ? `${completeness.score}%` : "0%" }}
          />
        </div>
      </div>

      <div className="flex items-center justify-between gap-2 text-xs">
        {isError ? (
          <>
            <span className="text-muted-foreground">
              Showing partial profile data
            </span>
            {onRetry && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={onRetry}
                className="h-6 px-2 text-xs gap-1"
              >
                <RefreshCw className="size-3" aria-hidden="true" />
                Retry
              </Button>
            )}
          </>
        ) : (
          <>
            <span className="text-muted-foreground">
              {completeness.isComplete
                ? "Your business profile is complete"
                : "Complete your profile to improve post quality"}
            </span>
            <Link
              href="/app/settings"
              className="font-medium text-primary hover:underline shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded-xs"
            >
              {completeness.isComplete ? "Edit" : "Improve"}
            </Link>
          </>
        )}
      </div>
    </div>
  );
}
