"use client";

import * as React from "react";
import {
  Activity,
  CircleCheck,
  CircleDashed,
  CircleX,
  LoaderCircle,
  MinusCircle,
  RotateCcw,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";
import { StatusBadge } from "@/components/app/StatusBadge";
import type { RunEventItem } from "@/lib/api";
import {
  buildActivityRows,
  formatDurationSeconds,
  formatStepDuration,
  type ActivityRow,
  type StepStatus,
} from "./activity-steps";

interface AgentActivityPanelProps {
  events: RunEventItem[];
  status?: string;
  elapsedSeconds: number;
  isRunning: boolean;
  needsReview?: boolean;
  onCancel?: () => void;
  isCancelling?: boolean;
  onRetryImage?: () => void;
  generateImage?: boolean;
  imageEnabled?: boolean | null;
  imageStatus?: string;
  imageUrl?: string | null;
  thumbUrl?: string | null;
}

function StepDot({ status }: { status: StepStatus }) {
  if (status === "running") {
    return (
      <LoaderCircle
        className="size-4 stroke-[1.75] text-status-info-fg animate-spin motion-reduce:animate-none bg-card"
        aria-hidden="true"
      />
    );
  }
  if (status === "failed") {
    return (
      <CircleX
        className="size-4 stroke-[1.75] text-status-danger-fg bg-card"
        aria-hidden="true"
      />
    );
  }
  if (status === "skipped") {
    return (
      <MinusCircle
        className="size-4 stroke-[1.75] text-muted-foreground bg-card"
        aria-hidden="true"
      />
    );
  }
  if (status === "pending") {
    return (
      <CircleDashed
        className="size-4 stroke-[1.75] text-muted-foreground bg-card"
        aria-hidden="true"
      />
    );
  }
  return (
    <CircleCheck
      className="size-4 stroke-[1.75] text-status-success-fg bg-card"
      aria-hidden="true"
    />
  );
}

function TimelineRow({
  row,
  isLast,
  nowMs,
  onRetryImage,
}: {
  row: ActivityRow;
  isLast: boolean;
  nowMs: number;
  onRetryImage?: () => void;
}) {
  const liveMs =
    row.status === "running" && row.startedAtMs !== null
      ? Math.max(0, nowMs - row.startedAtMs)
      : row.durationMs;

  const durationText = formatStepDuration(liveMs);
  const thumbSrc = row.thumbUrl || row.imageUrl;

  return (
    <div className="relative flex gap-3 pb-3.5 last:pb-0 animate-in fade-in-0 slide-in-from-bottom-1 duration-150 motion-reduce:animate-none">
      {/* Continuous vertical connector between dots only */}
      <div className="relative flex flex-col items-center shrink-0 pt-0.5">
        <div className="z-10 flex items-center justify-center rounded-full bg-card">
          <StepDot status={row.status} />
        </div>
        {!isLast && (
          <div
            className="w-px flex-1 bg-border mt-1 -mb-3.5"
            aria-hidden="true"
          />
        )}
      </div>

      <div className="min-w-0 flex-1 flex items-start justify-between gap-3">
        <div className="min-w-0 space-y-0.5">
          <p className="text-[13px] font-normal text-foreground leading-snug">
            {row.title}
          </p>
          {row.detail && (
            <p className="text-xs text-muted-foreground leading-normal truncate">
              {row.detail}
            </p>
          )}
          {row.id === "image" && row.status === "done" && thumbSrc && (
            <div className="pt-1.5">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={thumbSrc}
                alt="Generated post thumbnail"
                className="size-10 rounded-md border border-border object-cover bg-muted"
              />
            </div>
          )}
          {row.id === "image" && row.status === "failed" && onRetryImage && (
            <div className="pt-1.5">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={onRetryImage}
                className="h-7 px-2.5 text-xs gap-1.5"
              >
                <RotateCcw className="size-3 stroke-[1.75]" />
                <span>Retry</span>
              </Button>
            </div>
          )}
        </div>

        {durationText && (
          <span className="font-mono text-xs text-muted-foreground tabular-nums shrink-0 pt-0.5">
            {durationText}
          </span>
        )}
      </div>
    </div>
  );
}

export function AgentActivityPanel({
  events,
  status,
  elapsedSeconds,
  isRunning,
  needsReview = false,
  onCancel,
  isCancelling = false,
  onRetryImage,
  generateImage = false,
  imageEnabled = null,
  imageStatus,
  imageUrl,
  thumbUrl,
}: AgentActivityPanelProps) {
  const [showTechnical, setShowTechnical] = React.useState(false);
  const [nowMs, setNowMs] = React.useState<number>(() => Date.now());
  const scrollRef = React.useRef<HTMLDivElement | null>(null);
  const pinnedToBottomRef = React.useRef(true);

  const isFailed =
    status === "failed_error" ||
    status === "failed" ||
    status === "timed_out" ||
    status === "interrupted" ||
    events.some((e) => e.type === "run_failed");

  const isDone =
    !isRunning &&
    !isFailed &&
    (status === "succeeded" ||
      status === "completed" ||
      status === "done" ||
      events.some((e) => e.type === "run_completed"));

  const { rows, revisionCount } = React.useMemo(
    () =>
      buildActivityRows(events, {
        isRunning,
        isFailed,
        isDone,
        imageState: {
          enabled: imageEnabled,
          legacyEnabled: generateImage,
          status: imageStatus,
          imageUrl,
          thumbUrl,
        },
      }),
    [events, isRunning, isFailed, isDone, imageEnabled, generateImage, imageStatus, imageUrl, thumbUrl]
  );

  const imageRow = rows.find((r) => r.id === "image");
  const isImageInProgress = Boolean(
    imageRow && (imageRow.status === "pending" || imageRow.status === "running")
  );
  const isAllDone = isDone && !isImageInProgress;

  const hasRunningRow = rows.some((r) => r.status === "running");

  React.useEffect(() => {
    if (!hasRunningRow) return;
    const id = window.setInterval(() => setNowMs(Date.now()), 200);
    return () => window.clearInterval(id);
  }, [hasRunningRow]);

  const handleScroll = React.useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    pinnedToBottomRef.current = distanceFromBottom < 24;
  }, []);

  React.useEffect(() => {
    const el = scrollRef.current;
    if (!el || !pinnedToBottomRef.current) return;
    el.scrollTop = el.scrollHeight;
  }, [rows.length, events.length]);

  const badgeStatus = isRunning
    ? "running"
    : isFailed
      ? "run_failed"
      : isImageInProgress
        ? "generating_image"
        : isAllDone
          ? needsReview
            ? "review_suggested"
            : "ready_to_post"
          : "running";

  const formattedTotal = formatDurationSeconds(elapsedSeconds);

  return (
    <Card className="border border-border bg-card shadow-none rounded-lg">
      <CardHeader className="p-4 sm:p-5 pb-3 border-b border-border flex flex-row items-center justify-between gap-2 space-y-0">
        <div className="flex items-center gap-2 min-w-0">
          <Activity
            className="size-4 stroke-[1.75] text-muted-foreground shrink-0"
            aria-hidden="true"
          />
          <CardTitle className="text-sm font-medium text-foreground truncate">
            Agent activity
          </CardTitle>
          <span className="text-xs text-muted-foreground tabular-nums shrink-0">
            {formattedTotal}
          </span>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <StatusBadge status={badgeStatus} />
          {isRunning && onCancel && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={onCancel}
              disabled={isCancelling}
              className="h-7 px-2 text-xs text-muted-foreground"
            >
              {isCancelling ? "Stopping..." : "Stop"}
            </Button>
          )}
        </div>
      </CardHeader>

      <CardContent className="p-4 sm:p-5 space-y-4">
        <div
          ref={scrollRef}
          onScroll={handleScroll}
          className="max-h-[420px] overflow-y-auto pr-1"
        >
          {rows.length === 0 ? (
            <div className="flex items-center gap-2.5 text-sm text-muted-foreground py-2">
              <LoaderCircle className="size-4 stroke-[1.75] animate-spin motion-reduce:animate-none text-status-info-fg" />
              <span>Starting writing agents...</span>
            </div>
          ) : (
            <div className="py-0.5">
              {rows.map((row, idx) => (
                <TimelineRow
                  key={row.id}
                  row={row}
                  isLast={idx === rows.length - 1}
                  nowMs={nowMs}
                  onRetryImage={onRetryImage}
                />
              ))}
            </div>
          )}
        </div>

        {isAllDone && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
            <p className="text-xs font-medium text-foreground tabular-nums">
              Draft ready. {revisionCount}{" "}
              {revisionCount === 1 ? "revision" : "revisions"}. {formattedTotal}.
            </p>
            <StatusBadge status={needsReview ? "review_suggested" : "ready_to_post"} />
          </div>
        )}

        <div className="space-y-3 border-t border-border pt-3">
          <div className="flex items-center justify-between">
            <Label
              htmlFor="technical-details-toggle"
              className="text-xs font-normal text-muted-foreground cursor-pointer"
            >
              Technical details
            </Label>
            <Switch
              id="technical-details-toggle"
              checked={showTechnical}
              onCheckedChange={setShowTechnical}
            />
          </div>

          {showTechnical && events.length > 0 && (
            <div className="max-h-56 overflow-y-auto rounded-md border border-border bg-muted/50 p-2.5 font-mono text-[11px] leading-relaxed text-muted-foreground space-y-1">
              {events.map((evt) => (
                <div key={evt.seq} className="break-words">
                  <span className="text-foreground">#{evt.seq}</span>{" "}
                  <span>[{evt.type}]</span>{" "}
                  {evt.agent ? <span>({evt.agent}) </span> : null}
                  <span>{evt.message}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
