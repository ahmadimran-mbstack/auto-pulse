import * as React from "react";
import { Skeleton } from "@/components/ui/skeleton";

// Loading placeholder matching the new Overview layout (3 top cards + 2 middle cards + 2-col posts)
export function OverviewSkeleton() {
  return (
    <div className="p-4 sm:p-6 lg:p-8 space-y-5 w-full max-w-full min-w-0 overflow-x-hidden animate-pulse">
      {/* Row of 3 top KPI/summary cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 w-full min-w-0">
        {Array.from({ length: 3 }).map((_, idx) => (
          <div
            key={idx}
            className="rounded-xl border border-card-border bg-card p-4 h-[136px] flex flex-col justify-between"
          >
            <div className="flex items-start justify-between">
              <Skeleton className="h-4 w-28" />
              <Skeleton className="size-9 rounded-lg" />
            </div>
            <div className="space-y-2">
              <Skeleton className="h-7 w-24" />
              <Skeleton className="h-1.5 w-full rounded-full" />
            </div>
            <Skeleton className="h-3.5 w-40" />
          </div>
        ))}
      </div>

      {/* Row: Analytics + Today (side by side) */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 w-full min-w-0">
        <div className="space-y-2.5 min-w-0">
          <Skeleton className="h-5 w-24" />
          <div className="rounded-xl border border-card-border bg-card p-4 space-y-3 h-[210px]">
            <div className="flex justify-between items-center pb-2 border-b border-border">
              <Skeleton className="h-5 w-28" />
              <Skeleton className="h-6 w-24 rounded-md" />
            </div>
            <Skeleton className="h-8 w-full rounded-lg" />
            <Skeleton className="h-8 w-full rounded-lg" />
            <Skeleton className="h-8 w-full rounded-lg" />
          </div>
        </div>

        <div className="space-y-2.5 min-w-0">
          <Skeleton className="h-5 w-20" />
          <div className="rounded-xl border border-card-border bg-card p-4 flex flex-col justify-between h-[210px]">
            <div className="flex items-center justify-between gap-4">
              <div className="flex items-center gap-3 min-w-0">
                <Skeleton className="size-14 rounded-md shrink-0" />
                <div className="space-y-2 min-w-0">
                  <Skeleton className="h-4 w-44 max-w-full" />
                  <Skeleton className="h-3 w-28" />
                </div>
              </div>
              <Skeleton className="h-8 w-20 rounded-md shrink-0" />
            </div>
            <Skeleton className="h-10 w-full rounded-md" />
          </div>
        </div>
      </div>

      {/* Posts / Drafts section */}
      <div className="space-y-4 min-w-0">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <Skeleton className="h-5 w-28" />
          <Skeleton className="h-9 w-72 rounded-lg" />
        </div>
        <div className="flex flex-wrap sm:flex-nowrap items-center gap-2.5 h-auto sm:h-9 w-full">
          <Skeleton className="flex-1 min-w-[140px] h-9 rounded-lg" />
          <div className="flex items-center gap-2 shrink-0">
            <Skeleton className="size-9 rounded-lg" />
            <Skeleton className="h-9 w-16 rounded-lg" />
            <Skeleton className="h-9 w-36 rounded-full" />
          </div>
        </div>
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {Array.from({ length: 4 }).map((_, i) => (
            <div
              key={i}
              className="rounded-xl border border-card-border bg-card p-4 space-y-3"
            >
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-3 min-w-0">
                  <Skeleton className="size-8 rounded-full shrink-0" />
                  <div className="space-y-1.5 min-w-0">
                    <Skeleton className="h-4 w-44 max-w-full" />
                    <Skeleton className="h-3 w-24" />
                  </div>
                </div>
                <Skeleton className="size-7 rounded-full shrink-0" />
              </div>
              <Skeleton className="h-4 w-5/6" />
              <Skeleton className="h-3 w-32" />
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
