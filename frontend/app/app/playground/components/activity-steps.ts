import type { RunEventItem } from "@/lib/api";

export type StepStatus = "pending" | "running" | "done" | "failed" | "skipped";

export interface ActivityRow {
  id: string;
  title: string;
  detail?: string;
  status: StepStatus;
  startedAtMs: number | null;
  finishedAtMs: number | null;
  durationMs: number | null;
  imageUrl?: string | null;
  thumbUrl?: string | null;
  imageStatus?: string;
  isRevision?: boolean;
}

export function formatDurationSeconds(totalSeconds: number): string {
  const safe = Math.max(0, Math.round(totalSeconds));
  if (safe < 60) return `${safe}s`;
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return secs > 0 ? `${mins}m ${secs}s` : `${mins}m`;
}

export function formatStepDuration(durationMs: number | null): string {
  if (durationMs === null || !Number.isFinite(durationMs) || durationMs < 0) {
    return "";
  }
  const secs = durationMs / 1000;
  if (secs < 60) {
    return `${secs.toFixed(1)}s`;
  }
  const mins = Math.floor(secs / 60);
  const rem = Math.round(secs % 60);
  return rem > 0 ? `${mins}m ${rem}s` : `${mins}m`;
}

function parseEventTimeMs(evt: RunEventItem, baseMs: number | null): number | null {
  if (evt.time) {
    const t = Date.parse(evt.time);
    if (!Number.isNaN(t)) return t;
  }
  if (typeof evt.elapsed_ms === "number" && baseMs !== null) {
    return baseMs + evt.elapsed_ms;
  }
  return null;
}

function resolveStepMeta(evt: RunEventItem): {
  key: string;
  title: string;
  orderHint: number;
  isRevision?: boolean;
} | null {
  const type = (evt.type || "").toLowerCase();
  const agent = (evt.agent || "").toLowerCase();
  const payload = (evt.payload || {}) as Record<string, unknown>;
  const round = typeof payload.round === "number"
    ? payload.round
    : typeof payload.round === "string" && payload.round
      ? Number(payload.round)
      : 0;

  if (type === "run_started") {
    return null;
  }

  if (
    type === "image_pending" ||
    type === "image_started" ||
    type === "image_completed" ||
    type === "image_failed" ||
    type === "image_skipped"
  ) {
    return { key: "image", title: "Generating image", orderHint: 500 };
  }

  if (type === "run_completed") {
    return { key: "ready", title: "Ready to post", orderHint: 700 };
  }

  if (type === "run_failed") {
    return { key: "failed", title: "Run failed", orderHint: 700 };
  }

  if (type === "topic_chosen" || type === "topic_selected" || agent === "topic finder" || agent === "finder") {
    return { key: "topic", title: "Choosing a topic", orderHint: 10 };
  }

  if (type === "hook_chosen" || agent === "hook strategist" || agent === "gtm") {
    return { key: "hook", title: "Planning the hook", orderHint: 20 };
  }

  if (type === "revision_note" || agent === "editor") {
    const revNum = Math.max(1, round || 1);
    return {
      key: `revision-${revNum}`,
      title: `Revision ${revNum}`,
      orderHint: 200 + revNum * 10,
      isRevision: true,
    };
  }

  if (type === "draft_ready" || type === "draft_written" || agent === "writer" || agent === "drafter") {
    if (round > 1) {
      const revNum = round - 1;
      return {
        key: `revision-${revNum}`,
        title: `Revision ${revNum}`,
        orderHint: 200 + revNum * 10,
        isRevision: true,
      };
    }
    return { key: "draft", title: "Writing the draft", orderHint: 30 };
  }

  if (type === "check_result" || type === "rewrite_requested" || agent === "ai-writing checker" || agent === "detector") {
    if (round > 1) {
      const revNum = round - 1;
      return {
        key: `revision-${revNum}`,
        title: `Revision ${revNum}`,
        orderHint: 200 + revNum * 10,
        isRevision: true,
      };
    }
    return { key: "check", title: "Checking the draft", orderHint: 40 };
  }

  return { key: `other-${evt.seq}`, title: evt.message || "Working", orderHint: 50 };
}

function extractOneLineDetail(evt: RunEventItem, key: string): string | undefined {
  const type = (evt.type || "").toLowerCase();
  const payload = (evt.payload || {}) as Record<string, unknown>;

  if (key === "topic" && payload.topic_title) {
    return String(payload.topic_title);
  }
  if (key === "hook" && payload.hook_style) {
    return `Style: ${String(payload.hook_style).replace(/_/g, " ")}`;
  }
  if (type === "revision_note") {
    return String(payload.note || evt.message || "").trim() || undefined;
  }
  if (type === "check_result" && typeof payload.ai_score === "number") {
    return `Score ${payload.ai_score}/100`;
  }
  if (type === "image_pending") {
    return "Waiting to generate image";
  }
  if (type === "image_skipped") {
    return "Skipped";
  }
  if (type === "image_started") {
    return "Generating image...";
  }
  if (type === "image_completed") {
    return payload.image_status === "fallback_layout"
      ? "Simple layout used"
      : "Image ready";
  }
  if (type === "image_failed") {
    const details = payload.details as Record<string, unknown> | undefined;
    const reason =
      typeof details?.reason === "string" && details.reason.trim()
        ? details.reason.trim()
        : undefined;
    return reason ? `Failed: ${reason}` : "Image generation failed";
  }
  return undefined;
}

export function buildActivityRows(
  events: RunEventItem[],
  options: {
    isRunning: boolean;
    isFailed: boolean;
    isDone: boolean;
    imageState?: {
      enabled?: boolean | null;
      legacyEnabled?: boolean;
      status?: string;
      imageUrl?: string | null;
      thumbUrl?: string | null;
    };
  }
): {
  rows: ActivityRow[];
  revisionCount: number;
} {
  const baseMs = events.length > 0 && events[0].time ? Date.parse(events[0].time) : null;
  const validBaseMs = baseMs !== null && !Number.isNaN(baseMs) ? baseMs : null;

  const map = new Map<
    string,
    ActivityRow & { orderHint: number; lastSeq: number }
  >();

  let prevFinishMs: number | null = validBaseMs;

  for (const evt of events) {
    const meta = resolveStepMeta(evt);
    const evtTimeMs = parseEventTimeMs(evt, validBaseMs);
    if (!meta) {
      if (evtTimeMs !== null) prevFinishMs = evtTimeMs;
      continue;
    }

    const type = (evt.type || "").toLowerCase();
    const payload = (evt.payload || {}) as Record<string, unknown>;
    const detail = extractOneLineDetail(evt, meta.key);

    const existing = map.get(meta.key);
    const startMs = existing?.startedAtMs ?? evtTimeMs ?? prevFinishMs;
    const endMs = evtTimeMs ?? existing?.finishedAtMs ?? startMs;

    let nextStatus: StepStatus = existing?.status ?? "running";
    if (type === "image_skipped" || evt.status === "skipped") {
      nextStatus = "skipped";
    } else if (type === "image_pending" || evt.status === "pending") {
      if (
        existing?.status !== "running" &&
        existing?.status !== "done" &&
        existing?.status !== "failed"
      ) {
        nextStatus = "pending";
      }
    } else if (type === "run_failed" || type === "image_failed" || evt.status === "failed") {
      nextStatus = "failed";
    } else if (
      type === "agent_completed" ||
      type === "topic_chosen" ||
      type === "hook_chosen" ||
      type === "draft_ready" ||
      type === "check_result" ||
      type === "image_completed" ||
      type === "run_completed" ||
      evt.status === "done"
    ) {
      nextStatus = "done";
    } else if (type === "agent_started" || type === "image_started" || evt.status === "working" || evt.status === "running") {
      if (existing?.status !== "done" && existing?.status !== "failed") {
        nextStatus = "running";
      }
    }

    const thumbUrl =
      typeof payload.thumb_url === "string" ? payload.thumb_url : existing?.thumbUrl ?? null;
    const imageUrl =
      typeof payload.image_url === "string" ? payload.image_url : existing?.imageUrl ?? null;
    const imageStatus =
      typeof payload.image_status === "string" ? payload.image_status : existing?.imageStatus;

    const durationMs =
      startMs !== null && endMs !== null && endMs >= startMs
        ? Math.max(endMs - startMs, nextStatus === "done" && prevFinishMs !== null && startMs === endMs ? Math.max(0, endMs - prevFinishMs) : endMs - startMs)
        : existing?.durationMs ?? null;

    map.set(meta.key, {
      id: meta.key,
      title: meta.title,
      detail: detail ?? existing?.detail,
      status: nextStatus,
      startedAtMs: startMs,
      finishedAtMs: endMs,
      durationMs,
      imageUrl,
      thumbUrl,
      imageStatus,
      isRevision: meta.isRevision,
      orderHint: meta.orderHint,
      lastSeq: evt.seq,
    });

    if (evtTimeMs !== null) {
      prevFinishMs = evtTimeMs;
    }
  }

  // If the run has finished or failed, no earlier step should remain stuck as "running"
  if (!options.isRunning) {
    for (const row of map.values()) {
      if (row.status === "running") {
        row.status = options.isFailed ? "failed" : "done";
      }
    }
  } else {
    // Only the latest active non-done row should spin; earlier rows that emitted a result are done
    const all = Array.from(map.values());
    const lastRunningIdx = all.reduce(
      (acc, item, idx) => (item.status === "running" ? idx : acc),
      -1
    );
    all.forEach((item, idx) => {
      if (item.status === "running" && idx < lastRunningIdx) {
        item.status = "done";
      }
    });
  }

  // Derive image row from frontend/run state if backend image_* events are not present
  if (!map.has("image") && options.imageState) {
    const { enabled, legacyEnabled, status: imgStatus, imageUrl, thumbUrl } = options.imageState;
    if (imageUrl || imgStatus === "ready" || imgStatus === "fallback_layout") {
      map.set("image", {
        id: "image",
        title: "Generating image",
        detail: imgStatus === "fallback_layout" ? "Simple layout used" : "Image ready",
        status: "done",
        startedAtMs: null,
        finishedAtMs: null,
        durationMs: null,
        imageUrl: imageUrl ?? null,
        thumbUrl: thumbUrl ?? null,
        imageStatus: imgStatus,
        orderHint: 500,
        lastSeq: 999998,
      });
    } else if (imgStatus === "generating") {
      map.set("image", {
        id: "image",
        title: "Generating image",
        detail: "Generating image...",
        status: "running",
        startedAtMs: Date.now(),
        finishedAtMs: null,
        durationMs: null,
        orderHint: 500,
        lastSeq: 999998,
      });
    } else if (imgStatus === "failed") {
      map.set("image", {
        id: "image",
        title: "Generating image",
        detail: "Image generation failed",
        status: "failed",
        startedAtMs: null,
        finishedAtMs: null,
        durationMs: null,
        orderHint: 500,
        lastSeq: 999998,
      });
    } else if (enabled === true && events.length > 0) {
      // Never infer "skipped" when image_enabled is true; wait in pending until image events arrive
      map.set("image", {
        id: "image",
        title: "Generating image",
        detail: "Waiting to generate image",
        status: "pending",
        startedAtMs: null,
        finishedAtMs: null,
        durationMs: null,
        orderHint: 500,
        lastSeq: 999998,
      });
    } else if (enabled === false && events.length > 0) {
      map.set("image", {
        id: "image",
        title: "Generating image",
        detail: "Skipped",
        status: "skipped",
        startedAtMs: null,
        finishedAtMs: null,
        durationMs: null,
        orderHint: 500,
        lastSeq: 999998,
      });
    } else if (enabled == null && legacyEnabled && events.length > 0) {
      // Legacy runs (image_enabled === null): preserve existing display behavior so old runs do not change
      map.set("image", {
        id: "image",
        title: "Generating image",
        detail: options.isDone ? "Skipped" : undefined,
        status: options.isDone ? "skipped" : "pending",
        startedAtMs: null,
        finishedAtMs: null,
        durationMs: null,
        orderHint: 500,
        lastSeq: 999998,
      });
    }
  }

  // Keep "Ready to post" and "Final checks" hidden while the image step is still pending or running
  const imageRow = map.get("image");
  const isImageInProgress = Boolean(
    imageRow && (imageRow.status === "pending" || imageRow.status === "running")
  );
  if (isImageInProgress) {
    map.delete("ready");
  } else {
    // Insert "Final checks" right before "Ready to post" when run completed
    const readyRow = map.get("ready");
    if (readyRow && !map.has("final-checks")) {
      map.set("final-checks", {
        id: "final-checks",
        title: "Final checks",
        status: "done",
        startedAtMs: readyRow.startedAtMs,
        finishedAtMs: readyRow.finishedAtMs,
        durationMs: readyRow.durationMs,
        orderHint: 650,
        lastSeq: readyRow.lastSeq,
      });
    }
  }

  const sorted = Array.from(map.values()).sort((a, b) => a.orderHint - b.orderHint);
  const revisionCount = sorted.filter((r) => r.isRevision).length;

  return {
    rows: sorted,
    revisionCount,
  };
}

export function shouldContinuePlaygroundPolling(params: {
  runId: string | null;
  isTerminal: boolean;
  isRunFailed: boolean;
  isTabHidden: boolean;
  imageEnabled: boolean | null;
  imageStatus: string;
  events: RunEventItem[];
  imagePollTimedOut: boolean;
}): { shouldPoll: boolean; isImageGenerating: boolean } {
  const hasImagePendingOrStartedEvt = params.events.some(
    (e) => e.type === "image_pending" || e.type === "image_started"
  );
  const hasImageDoneEvt = params.events.some(
    (e) =>
      e.type === "image_completed" ||
      e.type === "image_failed" ||
      e.type === "image_skipped"
  );
  const isImageTerminal =
    hasImageDoneEvt ||
    params.imageStatus === "ready" ||
    params.imageStatus === "fallback_layout" ||
    params.imageStatus === "failed";
  const isImageGenerating = Boolean(
    params.runId &&
      !params.isRunFailed &&
      !isImageTerminal &&
      (params.imageStatus === "generating" ||
        hasImagePendingOrStartedEvt ||
        params.imageEnabled === true)
  );
  const shouldPoll = Boolean(
    params.runId &&
      (!params.isTerminal || (isImageGenerating && !params.imagePollTimedOut)) &&
      !params.isTabHidden
  );
  return { shouldPoll, isImageGenerating };
}
