"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowUpRight,
  Check,
  ChevronDown,
  ChevronUp,
  CircleX,
  Copy,
  Image as ImageIcon,
  LoaderCircle,
  PenLine,
  RotateCcw,
} from "lucide-react";
import { env } from "@/lib/env";
import { toast } from "sonner";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { LimitMeter } from "@/components/app/ProgressBars";
import {
  ApiClientError,
  getPlaygroundImageConfig,
  getPlaygroundRunEvents,
  type RunEventItem,
  type RunEventsResponse,
} from "@/lib/api";
import { customizationKeys, getCompiledContext } from "@/lib/customization";
import type { BrandWarning } from "@/types/posts";
import {
  invalidateEntitlements,
  queryKeys,
  useCancelPlaygroundRunMutation,
  useCreatePlaygroundRunMutation,
  useEntitlements,
  useProfileQuery,
  useRunQuery,
} from "@/lib/queries";
import { UpgradeDialog } from "@/components/app/UpgradeDialog";
import { AgentActivityPanel } from "./AgentActivityPanel";
import { shouldContinuePlaygroundPolling } from "./activity-steps";

export interface AgentDraftMetadata {
  topic_title?: string;
  angle?: string;
  ai_score?: number;
  image_headline?: string;
  sources?: unknown[];
  first_comment?: string;
  post_id?: string;
  image_status?: string;
}

const GENERATE_IMAGE_STORAGE_KEY = "autopulse_playground_generate_image";

const WHILE_YOU_WAIT_TIPS = [
  "Short paragraphs (1–2 lines) are much easier to read on a phone.",
  "Lead with a specific observation or mistake rather than a broad summary.",
  "One clear takeaway per post beats three competing ideas.",
  "Concrete examples and real constraints make your point believable.",
  "Write the way you explain something to one smart colleague, not a stage.",
  "End with a genuine question you actually want people to answer.",
  "Put external links in the first comment instead of the main post when you can.",
  "Cut warm-up sentences at the top — start right at sentence two.",
];

function formatElapsedTimer(seconds: number): string {
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

interface AgentPlaygroundProps {
  userId: string;
  onUseInComposer?: (text: string, metadata?: AgentDraftMetadata) => void;
}

const TEMPORARY_PROBLEM_MESSAGE =
  "Something went wrong on our side. Your quota was not used. Try again in a minute.";

function formatRateLimitedMessage(retryAfter?: string | null): string {
  const secs = retryAfter ? Number.parseFloat(retryAfter) : 60;
  const mins = Math.max(1, Math.ceil((Number.isFinite(secs) && secs > 0 ? secs : 60) / 60));
  return `You are generating too fast. Try again in ${mins} ${mins === 1 ? "minute" : "minutes"}.`;
}

const TERMINAL_STATUSES = new Set([
  "done",
  "succeeded",
  "completed",
  "failed",
  "failed_quality",
  "failed_error",
  "timed_out",
  "interrupted",
  "cancelled",
]);

export function AgentPlayground({ userId, onUseInComposer }: AgentPlaygroundProps) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const qc = useQueryClient();
  const initialUrlRunId = searchParams.get("run");

  const [topicHint, setTopicHint] = React.useState("");
  const [generateImage, setGenerateImage] = React.useState<boolean>(() => {
    if (typeof window === "undefined") return true;
    const saved = window.localStorage.getItem(GENERATE_IMAGE_STORAGE_KEY);
    return saved === null ? true : saved === "true";
  });
  const [runId, setRunId] = React.useState<string | null>(initialUrlRunId);
  const [events, setEvents] = React.useState<RunEventItem[]>([]);
  const [lastSeq, setLastSeq] = React.useState<number>(0);
  const [runStatus, setRunStatus] = React.useState<string | undefined>(undefined);
  const [elapsedSeconds, setElapsedSeconds] = React.useState<number>(0);
  const [tipIndex, setTipIndex] = React.useState<number>(0);
  const [isTabHidden, setIsTabHidden] = React.useState<boolean>(
    typeof document !== "undefined" ? document.visibilityState === "hidden" : false
  );

  // Editor state & confirm-before-replace prompt state
  const [editorText, setEditorText] = React.useState<string>("");
  const [firstComment, setFirstComment] = React.useState<string>("");
  const [postImageUrl, setPostImageUrl] = React.useState<string | null>(null);
  const [imageStatus, setImageStatus] = React.useState<string>("none");
  const [runImageEnabled, setRunImageEnabled] = React.useState<boolean | null>(null);
  const [imagePollTimedOut, setImagePollTimedOut] = React.useState<boolean>(false);
  const [imageAltText, setImageAltText] = React.useState<string | null>(null);
  const [linkedPostId, setLinkedPostId] = React.useState<string | null>(null);
  const [brandWarning, setBrandWarning] = React.useState<{
    missing: string[];
    message: string;
    action_label: string;
    action_path: string;
  } | null>(null);
  const [pendingPost, setPendingPost] = React.useState<{
    text: string;
    firstComment?: string;
    metadata?: AgentDraftMetadata;
  } | null>(null);
  const [appliedRunId, setAppliedRunId] = React.useState<string | null>(null);
  const [copied, setCopied] = React.useState(false);
  const [copiedComment, setCopiedComment] = React.useState(false);
  const [mobilePanelOpen, setMobilePanelOpen] = React.useState(true);

  const createMutation = useCreatePlaygroundRunMutation();
  const cancelMutation = useCancelPlaygroundRunMutation();
  const { data: profile, isLoading: isProfileLoading } = useProfileQuery(userId);
  const { data: ent } = useEntitlements(userId);
  const [upgradeError, setUpgradeError] = React.useState<ApiClientError | null>(null);
  const [startError, setStartError] = React.useState<string | null>(null);
  const hasNiche = Boolean(profile?.niche_description?.trim());

  const contextQuery = useQuery({
    queryKey: customizationKeys.context(),
    queryFn: getCompiledContext,
    retry: false,
  });

  const imageConfigQuery = useQuery({
    queryKey: ["playground-image-config", userId],
    queryFn: getPlaygroundImageConfig,
    staleTime: 60_000,
    retry: false,
  });

  const handleToggleGenerateImage = (checked: boolean) => {
    setGenerateImage(checked);
    if (typeof window !== "undefined") {
      window.localStorage.setItem(GENERATE_IMAGE_STORAGE_KEY, String(checked));
    }
  };

  const policyMin = contextQuery.data?.compiled?.policy?.length_min ?? 800;
  const policyMax = contextQuery.data?.compiled?.policy?.length_max ?? 1200;

  const isRunFailedStatus = Boolean(
    runStatus &&
      (runStatus === "failed" ||
        runStatus === "failed_quality" ||
        runStatus === "failed_error" ||
        runStatus === "timed_out" ||
        runStatus === "interrupted" ||
        runStatus === "cancelled")
  );
  const isTerminal = Boolean(runStatus && TERMINAL_STATUSES.has(runStatus));
  const isRunning = Boolean(runId && !isTerminal);
  const { shouldPoll, isImageGenerating } = shouldContinuePlaygroundPolling({
    runId,
    isTerminal,
    isRunFailed: isRunFailedStatus,
    isTabHidden,
    imageEnabled: runImageEnabled,
    imageStatus,
    events,
    imagePollTimedOut,
  });

  // Hard cap on image polling after text finishes so the UI never polls forever
  React.useEffect(() => {
    if (!isTerminal || !isImageGenerating || imagePollTimedOut) return;
    const timer = setTimeout(() => {
      setImagePollTimedOut(true);
    }, 120_000);
    return () => clearTimeout(timer);
  }, [isTerminal, isImageGenerating, imagePollTimedOut]);

  React.useEffect(() => {
    if (isTerminal) {
      invalidateEntitlements(userId);
    }
  }, [isTerminal, userId]);

  const pgLimit = ent?.usage.playground_limit ?? null;
  const pgUsed = ent?.usage.playground_used ?? 0;
  const pgLeft = pgLimit !== null ? Math.max(0, pgLimit - pgUsed) : null;
  const pgTodayLimit = ent?.usage.playground_today_limit ?? null;
  const pgTodayUsed = ent?.usage.playground_today_used ?? 0;
  const isExpired = ent?.status === "expired";
  const isMonthlyReached = pgLeft !== null && pgLeft <= 0;
  const isDailyReached = pgTodayLimit !== null && pgTodayUsed >= pgTodayLimit;
  const quotaBlockedReason = isExpired
    ? "Your plan has expired."
    : isMonthlyReached
      ? `You have used all ${pgLimit} Playground runs this period.`
      : isDailyReached
        ? `Daily limit reached (${pgTodayUsed} of ${pgTodayLimit} today). Try again tomorrow.`
        : null;

  const syncRunIdToUrl = React.useCallback(
    (nextId: string | null) => {
      const params = new URLSearchParams(searchParams.toString());
      if (nextId) {
        params.set("run", nextId);
      } else {
        params.delete("run");
      }
      const qs = params.toString();
      router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [pathname, router, searchParams]
  );

  React.useEffect(() => {
    if (typeof document === "undefined") return;
    const handleVisibility = () => {
      setIsTabHidden(document.visibilityState === "hidden");
    };
    document.addEventListener("visibilitychange", handleVisibility);
    return () => document.removeEventListener("visibilitychange", handleVisibility);
  }, []);

  React.useEffect(() => {
    if (typeof window === "undefined" || runId) return;
    fetch(`/api/v1/playground/runs/active`, { credentials: "include" })
      .then((res) => (res.ok ? res.json() : null))
      .then((activeRun) => {
        if (activeRun && activeRun.id) {
          setRunId(activeRun.id);
          setRunStatus(activeRun.status);
          syncRunIdToUrl(activeRun.id);
          if (activeRun.elapsed_seconds) {
            setElapsedSeconds(Math.floor(activeRun.elapsed_seconds));
          }
        }
      })
      .catch(() => { });
  }, [runId, syncRunIdToUrl]);

  React.useEffect(() => {
    if (!isRunning && !(isImageGenerating && !imagePollTimedOut)) return;
    const timer = setInterval(() => {
      setElapsedSeconds((prev) => prev + 1);
    }, 1000);
    return () => clearInterval(timer);
  }, [isRunning, isImageGenerating, imagePollTimedOut]);

  React.useEffect(() => {
    if (!isRunning) return;
    const tipTimer = setInterval(() => {
      setTipIndex((prev) => (prev + 1) % WHILE_YOU_WAIT_TIPS.length);
    }, 5000);
    return () => clearInterval(tipTimer);
  }, [isRunning]);

  const eventsQuery = useQuery<RunEventsResponse>({
    queryKey: ["playground-events", userId, runId, lastSeq],
    queryFn: () => getPlaygroundRunEvents(runId!, lastSeq),
    enabled: Boolean(userId && shouldPoll),
    refetchIntervalInBackground: false,
    refetchInterval: () => {
      if (!shouldPoll) return false;
      return elapsedSeconds >= 30 ? 2000 : 1000;
    },
    staleTime: 0,
  });

  const { data: runData } = useRunQuery(
    userId,
    runId,
    shouldPoll ? 2000 : false
  );

  React.useEffect(() => {
    const data = eventsQuery.data;
    if (!data) return;
    if (data.status) {
      setRunStatus(data.status);
    }
    if (data.events && data.events.length > 0) {
      setEvents((prev) => {
        const existingSeqs = new Set(prev.map((e) => e.seq));
        const fresh = data.events.filter((e) => !existingSeqs.has(e.seq));
        if (fresh.length === 0) return prev;
        return [...prev, ...fresh];
      });
      setLastSeq(data.last_seq);
    }
  }, [eventsQuery.data]);

  React.useEffect(() => {
    if (!runData) return;
    if (runData.status) {
      setRunStatus(runData.status);
    }
    if (typeof runData.elapsed_seconds === "number" && runData.elapsed_seconds > elapsedSeconds) {
      setElapsedSeconds(Math.floor(runData.elapsed_seconds));
    }
  }, [runData, elapsedSeconds]);

  // A run can be briefly stamped interrupted/timed_out by a sibling process while the
  // executor is still finishing. Polling stops at those terminal states, so reconcile once
  // against the DB and let a genuine success replace the stale failure banner.
  const reconciledStatusesRef = React.useRef<Set<string>>(new Set());
  React.useEffect(() => {
    if (!userId || !runId || !runStatus) return;
    const STALE_FAILURE_STATUSES = new Set(["failed_error", "failed", "timed_out", "interrupted"]);
    if (!STALE_FAILURE_STATUSES.has(runStatus)) return;
    if (reconciledStatusesRef.current.has(runId)) return;
    reconciledStatusesRef.current.add(runId);
    const timer = setTimeout(() => {
      qc.refetchQueries({ queryKey: queryKeys.run(userId, runId) });
    }, 4000);
    return () => clearTimeout(timer);
  }, [userId, runId, runStatus, qc]);

  React.useEffect(() => {
    const imgStarted = events.find((e) => e.type === "image_started");
    const imgCompleted = [...events].reverse().find((e) => e.type === "image_completed");
    const imgFailed = [...events].reverse().find((e) => e.type === "image_failed");

    if (imgCompleted) {
      const p = (imgCompleted.payload || {}) as Record<string, unknown>;
      if (typeof p.image_url === "string" && p.image_url) {
        setPostImageUrl(p.image_url);
      }
      if (typeof p.image_status === "string") {
        setImageStatus(p.image_status);
      } else {
        setImageStatus("ready");
      }
      if (typeof p.image_alt_text === "string") {
        setImageAltText(p.image_alt_text);
      }
      if (p.brand_warning) {
        setBrandWarning(p.brand_warning as BrandWarning);
      }
    } else if (imgFailed) {
      setImageStatus("failed");
    } else if (imgStarted && imageStatus === "none") {
      setImageStatus("generating");
    }
  }, [events, imageStatus]);

  React.useEffect(() => {
    if (runData?.post_id) {
      setLinkedPostId(runData.post_id);
    }
    if (runData && "image_enabled" in runData) {
      setRunImageEnabled(runData.image_enabled ?? null);
    }
    if (runData?.image_status && runData.image_status !== "none") {
      setImageStatus(runData.image_status);
    }
    if (runData?.image_url) {
      setPostImageUrl(runData.image_url);
    }
    if (runData?.image_alt_text) {
      setImageAltText(runData.image_alt_text);
    }
    if (runData?.brand_warning) {
      setBrandWarning(runData.brand_warning as BrandWarning);
    }
  }, [runData]);

  React.useEffect(() => {
    const resultObj =
      (runData?.result as Record<string, unknown> | undefined) ||
      (runData?.best_draft as Record<string, unknown> | undefined);
    if (!resultObj) return;
    const imgUrlRaw = typeof resultObj.image_url === "string" ? resultObj.image_url : null;
    if (imgUrlRaw) {
      const resolved = imgUrlRaw.startsWith("http")
        ? imgUrlRaw
        : `${env.apiUrl.replace(/\/$/, "")}${imgUrlRaw}`;
      setPostImageUrl(resolved);
    }
    if ("brand_warning" in resultObj && resultObj.brand_warning) {
      setBrandWarning(resultObj.brand_warning as BrandWarning);
    }
  }, [runData]);

  React.useEffect(() => {
    if (!runId || appliedRunId === runId) return;

    const completedEvt = [...events].reverse().find((e) => e.type === "run_completed");
    const draftObj =
      (runStatus === "succeeded" || runStatus === "completed"
        ? (runData?.result as Record<string, unknown> | undefined) ||
          (runData?.best_draft as Record<string, unknown> | undefined)
        : runStatus === "cancelled"
          ? (runData?.best_draft as Record<string, unknown> | undefined)
          : undefined) ||
      (completedEvt?.payload?.final_post as Record<string, unknown> | undefined);

    const postText = draftObj?.post_text || draftObj?.caption;
    if (!postText || typeof postText !== "string") return;

    const fc = typeof draftObj?.first_comment === "string" ? draftObj.first_comment.trim() : "";
    const imgUrlRaw = typeof draftObj?.image_url === "string" ? draftObj.image_url : null;
    if (imgUrlRaw) {
      const resolvedImgUrl = imgUrlRaw.startsWith("http")
        ? imgUrlRaw
        : `${env.apiUrl.replace(/\/$/, "")}${imgUrlRaw}`;
      setPostImageUrl(resolvedImgUrl);
    }
    if (draftObj && "brand_warning" in draftObj) {
      const bw = draftObj.brand_warning as
        | { missing: string[]; message: string; action_label: string; action_path: string }
        | null
        | undefined;
      setBrandWarning(bw ?? null);
    }

    const meta: AgentDraftMetadata = {
      topic_title: (runData?.trace as Record<string, unknown> | undefined)?.topic_title as string | undefined,
      angle: ((runData?.trace as Record<string, unknown> | undefined)?.finder as Record<string, unknown> | undefined)?.angle as string | undefined,
      image_headline: draftObj?.image_headline as string | undefined,
      first_comment: fc || undefined,
    };

    setAppliedRunId(runId);

    if (editorText.trim().length > 0) {
      setPendingPost({ text: postText, firstComment: fc, metadata: meta });
    } else {
      setEditorText(postText);
      setFirstComment(fc);
      toast.success("Post saved to Drafts and ready in editor");
    }

    qc.invalidateQueries({ queryKey: queryKeys.all(userId) });
  }, [events, runData, runId, runStatus, appliedRunId, editorText, qc, userId]);

  const handleStartRun = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (isRunning || createMutation.isPending || !hasNiche) return;

    setStartError(null);
    try {
      const res = await createMutation.mutateAsync({
        topic_hint: topicHint.trim() || undefined,
        generate_image: generateImage,
      });
      setEvents([]);
      setLastSeq(0);
      setElapsedSeconds(0);
      setPostImageUrl(null);
      setImageStatus("none");
      setRunImageEnabled(generateImage);
      setImagePollTimedOut(false);
      setImageAltText(null);
      setLinkedPostId(null);
      setBrandWarning(null);
      setRunStatus(res.status || "queued");
      setAppliedRunId(null);
      setPendingPost(null);
      setRunId(res.run_id);
      syncRunIdToUrl(res.run_id);
      invalidateEntitlements(userId);
    } catch (err: unknown) {
      if (err instanceof ApiClientError && err.status === 403) {
        setUpgradeError(err);
        const msg =
          err.code === "trial_expired" || err.code === "subscription_expired"
            ? "Your plan has ended. Renew to keep generating posts."
            : err.message || "You have used your posts for today. It resets tomorrow.";
        setStartError(msg);
      } else if (err instanceof ApiClientError && err.status === 429) {
        const msg = formatRateLimitedMessage(err.retryAfter);
        setStartError(msg);
        toast.error(msg);
      } else {
        setStartError(TEMPORARY_PROBLEM_MESSAGE);
        toast.error(TEMPORARY_PROBLEM_MESSAGE);
      }
    }
  };

  const handleCancelRun = async () => {
    if (!runId || cancelMutation.isPending) return;
    try {
      const res = await cancelMutation.mutateAsync(runId);
      setRunStatus(res.status || "cancelled");
      toast.info("Run stopped");
    } catch {
      toast.error("Could not stop right now");
    }
  };

  const handleCopy = async () => {
    if (!editorText.trim()) return;
    await navigator.clipboard.writeText(editorText);
    setCopied(true);
    toast.success("Copied to clipboard");
    setTimeout(() => setCopied(false), 2000);
  };

  const handleCopyComment = async () => {
    if (!firstComment.trim()) return;
    await navigator.clipboard.writeText(firstComment);
    setCopiedComment(true);
    toast.success("First comment copied");
    setTimeout(() => setCopiedComment(false), 2000);
  };

  const isFailedError =
    runStatus === "failed_error" ||
    runStatus === "failed" ||
    runStatus === "timed_out" ||
    runStatus === "interrupted" ||
    events.some((e) => e.type === "run_failed");

  const traceObj = (runData?.trace || {}) as Record<string, unknown>;
  const failingGates = (runData as unknown as Record<string, unknown> | undefined)?.failing_gates;
  const needsReview = Boolean(
    traceObj.needs_review ||
    (Array.isArray(failingGates) && failingGates.length > 0)
  );

  return (
    <div className="space-y-4">
      {/* Topic input card */}
      <Card className="border border-border bg-card shadow-none rounded-lg">
        <CardContent className="p-4 sm:p-5">
          <form onSubmit={handleStartRun} className="space-y-2">
            <label
              htmlFor="topic-hint"
              className="text-xs font-medium text-foreground inline-flex items-center gap-1.5"
            >
              <span>Topic or angle hint</span>
              <span className="text-muted-foreground font-normal">(Optional)</span>
            </label>
            <div className="flex flex-col sm:flex-row gap-2">
              <Input
                id="topic-hint"
                type="text"
                placeholder="e.g. Why customers leave after one slow reply, or how to price your service"
                value={topicHint}
                onChange={(e) => setTopicHint(e.target.value)}
                disabled={isRunning || createMutation.isPending}
                className="flex-1 text-sm bg-card"
              />
              <Button
                type="submit"
                disabled={isRunning || createMutation.isPending || (!isProfileLoading && !hasNiche) || Boolean(quotaBlockedReason)}
                className="sm:w-auto font-medium text-sm gap-2"
              >
                {createMutation.isPending || isRunning ? (
                  <>
                    <LoaderCircle className="size-4 stroke-[1.75] animate-spin motion-reduce:animate-none" />
                    <span>Writing...</span>
                  </>
                ) : (
                  <>
                    <PenLine className="size-4 stroke-[1.75]" />
                    <span>Write with agents</span>
                  </>
                )}
              </Button>
            </div>
            <div className="flex items-start gap-2.5 pt-1">
              <Switch
                id="playground-generate-image"
                checked={generateImage}
                onCheckedChange={handleToggleGenerateImage}
                disabled={isRunning || createMutation.isPending}
              />
              <div className="space-y-0.5">
                <Label
                  htmlFor="playground-generate-image"
                  className="text-xs font-medium text-foreground cursor-pointer"
                >
                  Generate image
                </Label>
                <p className="text-xs text-muted-foreground">
                  {typeof imageConfigQuery.data?.median_image_seconds === "number"
                    ? `Adds about ${imageConfigQuery.data.median_image_seconds} seconds`
                    : "Adds a little extra time"}
                </p>
              </div>
            </div>
            {pgLeft !== null && pgLimit !== null && (
              <p className="text-xs text-muted-foreground tabular-nums">
                {pgLeft} of {pgLimit} runs left this month
                {pgTodayLimit !== null ? ` · today ${pgTodayUsed} of ${pgTodayLimit}` : ""}
              </p>
            )}
            {quotaBlockedReason ? (
              <p className="text-xs text-status-danger-fg">
                {quotaBlockedReason}{" "}
                <Link href="/app/billing" className="underline font-medium">
                  Upgrade plan
                </Link>
              </p>
            ) : !isProfileLoading && !hasNiche ? (
              <p className="text-xs text-status-danger-fg">
                Your niche description is empty.{" "}
                <Link href="/app/settings?tab=content" className="underline font-medium">
                  Fill it in Settings
                </Link>{" "}
                before running the writing agents.
              </p>
            ) : (
              <p className="text-xs text-muted-foreground">
                Leave empty to let AutoPulse choose a topic from your profile.
              </p>
            )}
          </form>
        </CardContent>
      </Card>

      {/* Categorized error banner with reference code */}
      {(isFailedError || startError) && (
        <Alert className="border-status-danger-border bg-status-danger-bg text-status-danger-fg">
          <CircleX className="size-4 stroke-[1.75]" />
          <AlertTitle className="font-medium">Could not complete run</AlertTitle>
          <AlertDescription className="text-xs mt-1 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="space-y-1">
              <span>
                {startError ||
                  runData?.error_detail ||
                  [...events].reverse().find((e) => e.type === "run_failed")?.message ||
                  TEMPORARY_PROBLEM_MESSAGE}
              </span>
              {runId && (
                <p className="text-[11px] text-muted-foreground font-mono">
                  Ref: {runId.slice(0, 8)}
                </p>
              )}
            </div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => handleStartRun()}
              className="h-8 text-xs shrink-0 font-medium bg-card text-foreground"
            >
              <RotateCcw className="size-4 stroke-[1.75] mr-1.5" />
              <span>Retry</span>
            </Button>
          </AlertDescription>
        </Alert>
      )}

      {/* Ask before replacing existing text in editor */}
      {pendingPost && (
        <Alert className="border-border bg-card">
          <AlertTitle className="text-sm font-medium text-foreground">
            Replace your current draft with the new post?
          </AlertTitle>
          <AlertDescription className="mt-2 flex items-center gap-2">
            <Button
              type="button"
              size="sm"
              className="h-8 text-xs"
              onClick={() => {
                setEditorText(pendingPost.text);
                setFirstComment(pendingPost.firstComment || "");
                setPendingPost(null);
                toast.success("Replaced draft with new post");
              }}
            >
              Replace
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-8 text-xs"
              onClick={() => setPendingPost(null)}
            >
              Keep mine
            </Button>
          </AlertDescription>
        </Alert>
      )}

      {/* Responsive layout: Editor + Activity changelog */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        {runId && (
          <div className="lg:col-span-5 lg:order-2 space-y-2">
            <div className="lg:hidden">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setMobilePanelOpen((prev) => !prev)}
                className="w-full justify-between text-xs bg-card"
              >
                <span>Agent activity</span>
                {mobilePanelOpen ? (
                  <ChevronUp className="size-4 stroke-[1.75]" />
                ) : (
                  <ChevronDown className="size-4 stroke-[1.75]" />
                )}
              </Button>
            </div>
            <div className={mobilePanelOpen ? "block" : "hidden lg:block"}>
              <AgentActivityPanel
                events={events}
                status={runStatus}
                elapsedSeconds={elapsedSeconds}
                isRunning={isRunning}
                needsReview={needsReview}
                onCancel={handleCancelRun}
                isCancelling={cancelMutation.isPending}
                generateImage={generateImage}
                imageEnabled={runImageEnabled}
                imageStatus={imageStatus}
                imageUrl={postImageUrl}
                onRetryImage={() => handleStartRun()}
              />
            </div>
          </div>
        )}

        <div className={runId ? "lg:col-span-7 lg:order-1 space-y-4" : "lg:col-span-12 space-y-4"}>
          <Card className="border border-border bg-card shadow-none rounded-lg">
            <CardHeader className="p-4 sm:p-5 pb-3 border-b border-border flex flex-row items-center justify-between gap-2 space-y-0">
              <CardTitle className="text-sm font-medium text-foreground">
                Post editor
              </CardTitle>
              <div className="flex items-center gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={handleCopy}
                  disabled={!editorText.trim()}
                  className="h-8 text-xs gap-1.5"
                >
                  {copied ? (
                    <Check className="size-4 stroke-[1.75]" />
                  ) : (
                    <Copy className="size-4 stroke-[1.75]" />
                  )}
                  <span>{copied ? "Copied" : "Copy"}</span>
                </Button>
                {onUseInComposer && (
                  <Button
                    type="button"
                    size="sm"
                    disabled={!editorText.trim() || isImageGenerating}
                    onClick={() =>
                      onUseInComposer(editorText, {
                        topic_title:
                          ((runData?.trace as Record<string, unknown> | undefined)?.topic_title as
                            | string
                            | undefined) || undefined,
                        image_headline: imageAltText || undefined,
                        first_comment: firstComment || undefined,
                        post_id: linkedPostId || runData?.post_id || undefined,
                        image_status: imageStatus,
                      })
                    }
                    className="h-8 text-xs gap-1.5"
                  >
                    <span>
                      {isImageGenerating ? "Waiting for image" : "Open in Composer"}
                    </span>
                    <ArrowUpRight className="size-4 stroke-[1.75]" />
                  </Button>
                )}
              </div>
            </CardHeader>
            <CardContent className="p-4 sm:p-5 space-y-4">
              {/* 1. Text area (or matching bordered skeleton in the exact same box) */}
              {isRunning && !editorText.trim() ? (
                <div className="min-h-[300px] rounded-md border border-border bg-card px-3 py-2.5 flex flex-col justify-between gap-4">
                  <div className="space-y-4">
                    <div className="flex items-center justify-between text-xs text-muted-foreground">
                      <span>
                        {events.length > 0
                          ? events[events.length - 1].message
                          : "Starting writing agents..."}
                      </span>
                      <span className="tabular-nums font-medium text-foreground">
                        {formatElapsedTimer(elapsedSeconds)}
                      </span>
                    </div>

                    {/* 6 short lines grouped into paragraphs with gaps */}
                    <div className="space-y-4 pt-1">
                      <div className="space-y-2">
                        <Skeleton className="h-3.5 w-[90%] motion-reduce:animate-none" />
                        <Skeleton className="h-3.5 w-[70%] motion-reduce:animate-none" />
                      </div>
                      <div className="space-y-2">
                        <Skeleton className="h-3.5 w-[95%] motion-reduce:animate-none" />
                        <Skeleton className="h-3.5 w-[60%] motion-reduce:animate-none" />
                      </div>
                      <div className="space-y-2">
                        <Skeleton className="h-3.5 w-[85%] motion-reduce:animate-none" />
                        <Skeleton className="h-3.5 w-[45%] motion-reduce:animate-none" />
                      </div>
                    </div>
                  </div>

                  <div className="rounded-md border border-border bg-muted/40 p-3 space-y-1">
                    <p className="text-xs font-medium text-foreground">While you wait</p>
                    <p className="text-xs text-muted-foreground">
                      {WHILE_YOU_WAIT_TIPS[tipIndex]}
                    </p>
                    <p className="text-[11px] text-muted-foreground/80 pt-0.5">
                      You can leave this page — your post will keep running and save to Drafts.
                    </p>
                  </div>
                </div>
              ) : (
                <Textarea
                  value={editorText}
                  onChange={(e) => setEditorText(e.target.value)}
                  placeholder="Your generated LinkedIn post will appear here, or start typing your own draft..."
                  className="min-h-[300px] resize-y text-sm leading-relaxed bg-card border-border focus-visible:ring-1 animate-in fade-in-0 duration-150 motion-reduce:animate-none"
                />
              )}

              {/* 2. Post image label + fixed 1:1 square image slot */}
              {(isImageGenerating || postImageUrl || imageStatus === "failed" || (isRunning && generateImage)) && (
                <div className="space-y-2">
                  <div className="flex items-center justify-between max-w-[360px]">
                    <span className="text-xs font-medium text-muted-foreground inline-flex items-center gap-1.5">
                      <ImageIcon className="size-3.5" />
                      <span>Post image</span>
                    </span>
                    {imageStatus === "fallback_layout" && (
                      <span className="text-xs text-muted-foreground">Simple layout</span>
                    )}
                  </div>
                  <div className="w-full max-w-[360px] aspect-square rounded-md border border-border bg-muted/30 overflow-hidden flex items-center justify-center">
                    {postImageUrl ? (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img
                        src={postImageUrl}
                        alt={imageAltText || "Generated post visual"}
                        className="size-full object-cover animate-in fade-in-0 duration-150 motion-reduce:animate-none"
                      />
                    ) : imageStatus === "failed" ? (
                      <div className="flex flex-col items-center gap-2 p-4 text-center">
                        <CircleX className="size-5 text-status-danger-fg" />
                        <p className="text-xs text-muted-foreground">
                          Could not generate image. Your post is ready.
                        </p>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => handleStartRun()}
                          className="h-7 px-2.5 text-xs gap-1.5"
                        >
                          <RotateCcw className="size-3 stroke-[1.75]" />
                          <span>Retry</span>
                        </Button>
                      </div>
                    ) : (
                      <Skeleton className="size-full rounded-none motion-reduce:animate-none" />
                    )}
                  </div>
                </div>
              )}

              {/* 3. Brand name warning (small inline notice) */}
              {brandWarning && (
                <div className="flex flex-col gap-2 rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs sm:flex-row sm:items-center sm:justify-between">
                  <div className="flex items-center gap-2 text-foreground">
                    <AlertTriangle className="size-3.5 shrink-0 text-amber-500" />
                    <span>{brandWarning.message}</span>
                  </div>
                  <Link
                    href={brandWarning.action_path || "/app/customize?tab=business"}
                    className="font-medium underline underline-offset-2 text-foreground shrink-0"
                  >
                    {brandWarning.action_label || "Add brand details"}
                  </Link>
                </div>
              )}

              {/* 4. Character meter at the very bottom of the card */}
              <LimitMeter
                current={editorText.length}
                min={policyMin}
                max={policyMax}
              />
            </CardContent>
          </Card>

          {firstComment.trim().length > 0 && (
            <Card className="border border-border bg-card shadow-none rounded-lg">
              <CardHeader className="p-4 sm:p-5 pb-3 border-b border-border flex flex-row items-center justify-between gap-2 space-y-0">
                <div>
                  <CardTitle className="text-sm font-medium text-foreground">
                    First comment
                  </CardTitle>
                  <p className="text-xs text-muted-foreground mt-0.5">
                    Paste this as your first comment after publishing.
                  </p>
                </div>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={handleCopyComment}
                  className="h-8 text-xs gap-1.5"
                >
                  {copiedComment ? (
                    <Check className="size-4 stroke-[1.75]" />
                  ) : (
                    <Copy className="size-4 stroke-[1.75]" />
                  )}
                  <span>{copiedComment ? "Copied" : "Copy"}</span>
                </Button>
              </CardHeader>
              <CardContent className="p-4 sm:p-5">
                <p className="text-sm text-foreground whitespace-pre-wrap leading-relaxed">
                  {firstComment}
                </p>
              </CardContent>
            </Card>
          )}
        </div>
      </div>
      <UpgradeDialog
        error={upgradeError}
        currentPlanId={ent?.plan_id}
        onClose={() => setUpgradeError(null)}
      />
    </div>
  );
}
