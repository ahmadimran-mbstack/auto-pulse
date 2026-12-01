"use client";

import * as React from "react";
import Link from "next/link";
import { ArrowRight, StickyNote } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { BusinessCompletenessResult } from "./business-completeness";

interface BusinessStickyNoteProps {
  completeness: BusinessCompletenessResult;
}

export function BusinessStickyNote({ completeness }: BusinessStickyNoteProps) {
  const { isComplete, missingFields } = completeness;

  const previewMissing = missingFields.slice(0, 3).join(", ");
  const extraCount = missingFields.length > 3 ? ` +${missingFields.length - 3} more` : "";
  const detailText =
    missingFields.length === 1
      ? `1 field missing: ${previewMissing}`
      : `${missingFields.length} fields missing: ${previewMissing}${extraCount}`;

  return (
    <div
      aria-hidden={isComplete}
      className={cn(
        "grid transition-all duration-300 ease-out",
        isComplete
          ? "grid-rows-[0fr] opacity-0 pointer-events-none -mb-4"
          : "grid-rows-[1fr] opacity-100"
      )}
    >
      <div className="min-h-0 overflow-hidden">
        <div
          role="region"
          aria-label="Complete your business info"
          className={cn(
            "flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-xl border border-status-warning-border border-l-4 border-l-status-warning-fg bg-status-warning-bg p-4 shadow-xs",
            "motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-top-2 motion-safe:duration-300"
          )}
        >
          <div className="flex items-start gap-3 min-w-0">
            <div className="flex size-9 shrink-0 items-center justify-center rounded-lg border border-status-warning-border bg-card text-status-warning-fg shadow-2xs -rotate-3">
              <StickyNote className="size-4" strokeWidth={1.75} aria-hidden="true" />
            </div>
            <div className="min-w-0 space-y-0.5">
              <h2 className="text-sm font-semibold text-foreground">
                Complete your business info
              </h2>
              <p className="text-xs text-muted-foreground leading-relaxed">
                Your posts are written from your business info. Finish it to get better drafts.
              </p>
              {!isComplete && (
                <p className="text-xs font-medium text-status-warning-fg pt-0.5">
                  {detailText}
                </p>
              )}
            </div>
          </div>

          <Button
            asChild
            size="sm"
            tabIndex={isComplete ? -1 : undefined}
            className="shrink-0 self-start sm:self-center gap-1.5"
          >
            <Link href="/app/settings">
              Complete now
              <ArrowRight className="size-3.5" aria-hidden="true" />
            </Link>
          </Button>
        </div>
      </div>
    </div>
  );
}
