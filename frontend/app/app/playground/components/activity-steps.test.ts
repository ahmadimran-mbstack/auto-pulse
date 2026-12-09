import { describe, it, expect } from "vitest";
import type { RunEventItem } from "@/lib/api";
import { buildActivityRows, shouldContinuePlaygroundPolling } from "./activity-steps";

function makeEvt(
  seq: number,
  type: string,
  overrides: Partial<RunEventItem> = {}
): RunEventItem {
  return {
    seq,
    time: `2026-12-09T10:00:0${seq}Z`,
    elapsed_ms: seq * 1000,
    type,
    agent: null,
    status: null,
    message: type,
    payload: {},
    ...overrides,
  };
}

describe("activity-steps image state handling", () => {
  it("toggle on, text committed, no image events yet: shows pending and hides Ready to post", () => {
    const events: RunEventItem[] = [
      makeEvt(1, "topic_chosen", { agent: "finder", status: "done" }),
      makeEvt(2, "run_completed", { agent: "editor", status: "done" }),
    ];

    const { rows } = buildActivityRows(events, {
      isRunning: false,
      isFailed: false,
      isDone: true,
      imageState: {
        enabled: true,
        status: "none",
      },
    });

    const imageRow = rows.find((r) => r.id === "image");
    expect(imageRow).toBeDefined();
    expect(imageRow?.status).toBe("pending");
    expect(rows.find((r) => r.id === "ready")).toBeUndefined();
    expect(rows.find((r) => r.id === "final-checks")).toBeUndefined();
  });

  it("toggle off: image step is skipped and Ready to post is shown", () => {
    const events: RunEventItem[] = [
      makeEvt(1, "image_skipped", { agent: "image", status: "skipped" }),
      makeEvt(2, "topic_chosen", { agent: "finder", status: "done" }),
      makeEvt(3, "run_completed", { agent: "editor", status: "done" }),
    ];

    const { rows } = buildActivityRows(events, {
      isRunning: false,
      isFailed: false,
      isDone: true,
      imageState: {
        enabled: false,
        status: "none",
      },
    });

    const imageRow = rows.find((r) => r.id === "image");
    expect(imageRow?.status).toBe("skipped");
    expect(rows.find((r) => r.id === "ready")?.status).toBe("done");
  });

  it("image_enabled null (legacy run): preserves legacy display behavior", () => {
    const events: RunEventItem[] = [
      makeEvt(1, "topic_chosen", { agent: "finder", status: "done" }),
      makeEvt(2, "run_completed", { agent: "editor", status: "done" }),
    ];

    const { rows } = buildActivityRows(events, {
      isRunning: false,
      isFailed: false,
      isDone: true,
      imageState: {
        enabled: null,
        legacyEnabled: true,
        status: "none",
      },
    });

    const imageRow = rows.find((r) => r.id === "image");
    expect(imageRow?.status).toBe("skipped");
  });

  it("failed image shows failed status with reason from details (never 'Image skipped')", () => {
    const events: RunEventItem[] = [
      makeEvt(1, "image_pending", { agent: "image", status: "pending" }),
      makeEvt(2, "image_started", { agent: "image", status: "running" }),
      makeEvt(3, "image_failed", {
        agent: "image",
        status: "failed",
        message: "Image failed: timed out",
        payload: { image_status: "failed", details: { reason: "timed out" } },
      }),
      makeEvt(4, "run_completed", { agent: "editor", status: "done" }),
    ];

    const { rows } = buildActivityRows(events, {
      isRunning: false,
      isFailed: false,
      isDone: true,
      imageState: {
        enabled: true,
        status: "failed",
      },
    });

    const imageRow = rows.find((r) => r.id === "image");
    expect(imageRow?.status).toBe("failed");
    expect(imageRow?.detail).toBe("Failed: timed out");
    expect(imageRow?.detail).not.toContain("Image skipped");
    expect(rows.find((r) => r.id === "ready")?.status).toBe("done");
  });

  it("renders identical rows live and after reload for the same stored run", () => {
    const storedEvents: RunEventItem[] = [
      makeEvt(1, "image_pending", { agent: "image", status: "pending" }),
      makeEvt(2, "topic_chosen", { agent: "finder", status: "done" }),
      makeEvt(3, "run_completed", { agent: "editor", status: "done" }),
      makeEvt(4, "image_started", { agent: "image", status: "running" }),
      makeEvt(5, "image_completed", {
        agent: "image",
        status: "done",
        payload: { image_status: "ready", image_url: "/img.png" },
      }),
    ];

    const liveResult = buildActivityRows(storedEvents, {
      isRunning: false,
      isFailed: false,
      isDone: true,
      imageState: { enabled: true, status: "ready", imageUrl: "/img.png" },
    });

    const reloadResult = buildActivityRows([...storedEvents], {
      isRunning: false,
      isFailed: false,
      isDone: true,
      imageState: { enabled: true, status: "ready", imageUrl: "/img.png" },
    });

    expect(reloadResult).toEqual(liveResult);
  });

  it("continues polling while image is pending/running after text finishes, and stops on done/failed/timeout", () => {
    // Text finished (isTerminal=true), image pending -> keep polling
    const pendingRes = shouldContinuePlaygroundPolling({
      runId: "run-1",
      isTerminal: true,
      isRunFailed: false,
      isTabHidden: false,
      imageEnabled: true,
      imageStatus: "generating",
      events: [makeEvt(1, "image_pending"), makeEvt(2, "run_completed")],
      imagePollTimedOut: false,
    });
    expect(pendingRes.isImageGenerating).toBe(true);
    expect(pendingRes.shouldPoll).toBe(true);

    // Image completed -> stop polling
    const doneRes = shouldContinuePlaygroundPolling({
      runId: "run-1",
      isTerminal: true,
      isRunFailed: false,
      isTabHidden: false,
      imageEnabled: true,
      imageStatus: "ready",
      events: [makeEvt(1, "image_pending"), makeEvt(2, "image_completed")],
      imagePollTimedOut: false,
    });
    expect(doneRes.isImageGenerating).toBe(false);
    expect(doneRes.shouldPoll).toBe(false);

    // Image failed -> stop polling
    const failedRes = shouldContinuePlaygroundPolling({
      runId: "run-1",
      isTerminal: true,
      isRunFailed: false,
      isTabHidden: false,
      imageEnabled: true,
      imageStatus: "failed",
      events: [makeEvt(1, "image_pending"), makeEvt(2, "image_failed")],
      imagePollTimedOut: false,
    });
    expect(failedRes.isImageGenerating).toBe(false);
    expect(failedRes.shouldPoll).toBe(false);

    // Hard cap reached -> stop polling
    const capRes = shouldContinuePlaygroundPolling({
      runId: "run-1",
      isTerminal: true,
      isRunFailed: false,
      isTabHidden: false,
      imageEnabled: true,
      imageStatus: "generating",
      events: [makeEvt(1, "image_pending")],
      imagePollTimedOut: true,
    });
    expect(capRes.shouldPoll).toBe(false);
  });
});
