"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { env } from "@/lib/env";
import { formatDecisionDeadline } from "@/lib/posts";
import { PostPreview } from "@/app/components/PostPreview";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Skeleton } from "@/components/ui/skeleton";
import { Activity, AlertCircle, ArrowLeft, Loader2, RotateCcw, Trash2 } from "lucide-react";
import type { PublicApprovalData, PublicApprovalState } from "@/types/posts";

interface ApprovePageClientProps {
  token: string;
}

export function ApprovePageClient({ token }: ApprovePageClientProps) {
  const [data, setData] = useState<PublicApprovalData | null>(null);
  const [state, setState] = useState<PublicApprovalState | null>(null);
  const [loading, setLoading] = useState(true);
  const [isInvalidLink, setIsInvalidLink] = useState(false);
  const [networkError, setNetworkError] = useState<string | null>(null);

  // Submitting state for the decision action
  const [submittingDecision, setSubmittingDecision] = useState<"approved" | "rejected" | null>(null);
  const [updatingParagraphIdx, setUpdatingParagraphIdx] = useState<number | null>(null);
  const [stagedRemoveIdx, setStagedRemoveIdx] = useState<number | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  // Read optional ?remove=N hint from email without mutating on GET
  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const rawRemove = params.get("remove");
    if (rawRemove !== null && /^\d+$/.test(rawRemove)) {
      setStagedRemoveIdx(Number(rawRemove));
    } else {
      setStagedRemoveIdx(null);
    }
  }, [token]);

  // Ref to programmatically move focus to the updated heading on state changes
  const headingRef = useRef<HTMLHeadingElement | null>(null);

  // Focus the heading whenever state changes
  useEffect(() => {
    if (headingRef.current) {
      headingRef.current.focus();
    }
  }, [state, isInvalidLink, networkError]);

  // Fetch the public approval payload on initial mount
  useEffect(() => {
    let isMounted = true;

    async function loadApprovalData() {
      setLoading(true);
      setNetworkError(null);
      setIsInvalidLink(false);

      const apiUrl = env.apiUrl.replace(/\/+$/, "");
      const url = `${apiUrl}/public/approvals/${encodeURIComponent(token)}`;

      try {
        const response = await fetch(url, {
          method: "GET",
          headers: {
            Accept: "application/json",
          },
        });

        if (!isMounted) return;

        if (response.status === 404) {
          setIsInvalidLink(true);
          return;
        }

        if (!response.ok) {
          const errData = await response.json().catch(() => ({}));
          const code = errData?.error?.code;
          if (code === "not_found") {
            setIsInvalidLink(true);
            return;
          }
          throw new Error(errData?.error?.message || "Failed to load approval details.");
        }

        const json: PublicApprovalData = await response.json();
        setData(json);
        setState(json.state);
      } catch (err: unknown) {
        if (!isMounted) return;
        const msg = err instanceof Error ? err.message : "Network error. Please try again.";
        setNetworkError(msg);
      } finally {
        if (isMounted) {
          setLoading(false);
        }
      }
    }

    loadApprovalData();

    return () => {
      isMounted = false;
    };
  }, [token]);

  // Handles paragraph remove/restore via public PATCH endpoint
  async function handleParagraphToggle(index: number, remove: boolean) {
    setUpdatingParagraphIdx(index);
    setActionError(null);

    const apiUrl = env.apiUrl.replace(/\/+$/, "");
    const url = `${apiUrl}/public/approvals/${encodeURIComponent(token)}/paragraphs`;

    try {
      const response = await fetch(url, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify(remove ? { remove_index: index } : { restore_index: index }),
      });

      if (response.status === 410) {
        setState("expired");
        return;
      }

      if (!response.ok) {
        const errJson = await response.json().catch(() => ({}));
        throw new Error(
          errJson?.detail?.message ||
            errJson?.error?.message ||
            "Could not update paragraph."
        );
      }

      const updated: PublicApprovalData = await response.json();
      setData(updated);
      setState(updated.state);
      if (stagedRemoveIdx === index) {
        setStagedRemoveIdx(null);
      }
    } catch (err: unknown) {
      const msg =
        err instanceof Error ? err.message : "Network error while updating paragraph.";
      setActionError(msg);
    } finally {
      setUpdatingParagraphIdx(null);
    }
  }

  // Handles decision submission via public POST endpoint
  async function handleDecision(decision: "approved" | "rejected") {
    setSubmittingDecision(decision);
    setActionError(null);

    const apiUrl = env.apiUrl.replace(/\/+$/, "");
    const url = `${apiUrl}/public/approvals/${encodeURIComponent(token)}/decision`;
    const removedIndices = (data?.paragraphs || [])
      .filter((p) => p.removed)
      .map((p) => p.index);

    try {
      const response = await fetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify(
          decision === "approved" && data?.paragraphs && data.paragraphs.length > 0
            ? { decision, removed_paragraph_indices: removedIndices }
            : { decision }
        ),
      });

      if (response.status === 404) {
        setIsInvalidLink(true);
        return;
      }

      if (response.status === 410) {
        setState("expired");
        return;
      }

      if (response.status === 409) {
        const errJson = await response.json().catch(() => ({}));
        const msg = (errJson?.error?.message || "").toLowerCase();
        if (msg.includes("rejected")) {
          setState("rejected");
        } else {
          setState("approved");
        }
        return;
      }

      if (!response.ok) {
        const errJson = await response.json().catch(() => ({}));
        throw new Error(errJson?.error?.message || "Could not record decision.");
      }

      // Transition smoothly to chosen state
      setState(decision);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "Network error while saving decision.";
      setActionError(msg);
    } finally {
      setSubmittingDecision(null);
    }
  }

  // 404 Invalid Link State
  if (isInvalidLink) {
    return (
      <div className="min-h-screen bg-background text-foreground flex flex-col">
        <header className="border-b border-border bg-card px-6 h-14 flex items-center justify-between">
          <Link href="/" className="font-display font-semibold text-h3 text-foreground">
            AutoPulse
          </Link>
        </header>

        <main className="flex-1 form-container w-full mx-auto px-6 py-16 text-left space-y-4">
          <h1
            ref={headingRef}
            tabIndex={-1}
            className="text-h2 font-display text-foreground outline-none"
          >
            This post no longer exists
          </h1>
          <p className="text-body text-muted-foreground">
            The link you followed may be incorrect, expired, or the draft was deleted.
          </p>
          <div>
            <Button variant="link" asChild className="p-0 text-primary">
              <Link href="/" className="inline-flex items-center gap-1.5">
                <ArrowLeft className="size-4" />
                <span>Return to home</span>
              </Link>
            </Button>
          </div>
        </main>
      </div>
    );
  }

  // Loading skeleton
  if (loading) {
    return (
      <div className="min-h-screen bg-background text-foreground flex flex-col">
        <header className="border-b border-border bg-card px-6 h-14 flex items-center justify-between">
          <div className="font-display font-semibold text-h3 text-foreground">AutoPulse</div>
        </header>

        <main className="flex-1 form-container w-full mx-auto px-6 py-10 space-y-6 text-left">
          <div className="space-y-2">
            <Skeleton className="h-7 w-56" />
            <Skeleton className="h-4 w-72" />
          </div>
          <Skeleton className="aspect-square w-full rounded-lg" />
          <Skeleton className="h-28 w-full rounded-lg" />
        </main>
      </div>
    );
  }

  // Network error on initial load
  if (networkError || !data) {
    return (
      <div className="min-h-screen bg-background text-foreground flex flex-col">
        <header className="border-b border-border bg-card px-6 h-14 flex items-center justify-between">
          <div className="font-display font-semibold text-h3 text-foreground">AutoPulse</div>
        </header>

        <main className="flex-1 form-container w-full mx-auto px-6 py-16 text-left space-y-4">
          <h1
            ref={headingRef}
            tabIndex={-1}
            className="text-h2 font-display text-destructive outline-none"
          >
            Something went wrong
          </h1>
          <p className="text-body text-muted-foreground">{networkError || "Could not load post details."}</p>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => window.location.reload()}
          >
            Try again
          </Button>
        </main>
      </div>
    );
  }

  // Formatted deadline and publish time
  const formattedDeadline = formatDecisionDeadline(data.expires_at, data.timezone);
  const formattedPublishAt = formatDecisionDeadline(data.publish_at, data.timezone);

  // Directly construct image URL using the public image endpoint only when post has an image
  const apiUrlClean = env.apiUrl.replace(/\/+$/, "");
  const imageUrl =
    data.has_image !== false
      ? `${apiUrlClean}/public/approvals/${encodeURIComponent(token)}/image.png`
      : null;

  return (
    <div className="min-h-screen bg-background text-foreground flex flex-col">
      {/* Top clean header */}
      <header className="border-b border-border bg-card sticky top-0 z-40">
        <div className="form-container mx-auto px-6 h-14 flex items-center justify-between">
          <Link href="/" className="flex items-center gap-2 group">
            <div className="size-7 rounded-md bg-card border border-border flex items-center justify-center text-primary group-hover:border-primary/40 transition-colors">
              <Activity className="size-4" strokeWidth={2} />
            </div>
            <span className="font-display font-semibold text-h3 text-foreground">
              AutoPulse
            </span>
          </Link>
          <div className="text-caption text-muted-foreground font-mono">Post review</div>
        </div>
      </header>

      {/* Main post review body */}
      <main className="flex-1 form-container w-full mx-auto px-6 py-8 pb-32 sm:pb-12 text-left space-y-6">
        {/* Status header region with aria-live announcement */}
        <div aria-live="polite" className="space-y-1">
          {state === "pending" && (
            <>
              <h1
                ref={headingRef}
                tabIndex={-1}
                className="text-title font-display text-foreground outline-none"
              >
                Review today&apos;s post
              </h1>
              {formattedDeadline && (
                <p className="text-caption text-muted-foreground">
                  Decide before {formattedDeadline}. After that this draft is skipped.
                </p>
              )}
            </>
          )}

          {state === "approved" && (
            <Alert className="border-signal-line bg-signal-soft space-y-1">
              <h1
                ref={headingRef}
                tabIndex={-1}
                className="text-body font-medium text-primary outline-none"
              >
                Approved. It will be published around {formattedPublishAt || "the scheduled time"}.
              </h1>
              <p className="text-caption text-primary/80">
                You can close this tab now. AutoPulse will post it to your connected LinkedIn profile.
              </p>
            </Alert>
          )}

          {state === "rejected" && (
            <Alert variant="destructive" className="space-y-1">
              <h1
                ref={headingRef}
                tabIndex={-1}
                className="text-body font-medium outline-none"
              >
                Rejected. Nothing will be published for this draft.
              </h1>
              <p className="text-caption opacity-90">
                Your feedback helps tailor tomorrow&apos;s recommendations.
              </p>
            </Alert>
          )}

          {state === "expired" && (
            <Alert className="space-y-1">
              <h1
                ref={headingRef}
                tabIndex={-1}
                className="text-body font-medium text-muted-foreground outline-none"
              >
                This draft has expired. Nothing was published.
              </h1>
              <p className="text-caption text-muted-foreground">
                The scheduled publication window has passed.
              </p>
            </Alert>
          )}
        </div>

        {/* Action error banner */}
        {actionError && (
          <Alert variant="destructive">
            <AlertCircle className="size-4 shrink-0" />
            <AlertDescription className="text-caption">
              {actionError}
            </AlertDescription>
          </Alert>
        )}

        {/* Shared Post Preview with image, caption, and hashtags */}
        <PostPreview
          imageUrl={imageUrl}
          caption={data.caption}
          hashtags={data.hashtags}
          imageAlt={data.topic_title}
        />

        {/* Paragraph removal / restore editor while pending */}
        {state === "pending" && data.paragraphs && data.paragraphs.length > 1 && (
          <section
            aria-label="Edit paragraphs"
            className="space-y-3 rounded-lg border border-border bg-card p-4"
          >
            <div className="flex items-center justify-between gap-2">
              <div>
                <h2 className="text-body font-medium text-foreground">
                  Paragraphs ({data.paragraphs.filter((p) => !p.removed).length} of{" "}
                  {data.paragraphs.length} kept)
                </h2>
                <p className="text-caption text-muted-foreground">
                  Remove any paragraph you do not want published. Live caption: {data.caption.length} chars.
                </p>
              </div>
            </div>

            {stagedRemoveIdx !== null &&
              data.paragraphs.some((p) => p.index === stagedRemoveIdx && !p.removed) && (
                <Alert className="border-amber-500/40 bg-amber-500/10">
                  <AlertDescription className="flex flex-wrap items-center justify-between gap-2 text-caption">
                    <span>
                      Confirm removing paragraph {stagedRemoveIdx + 1}?
                    </span>
                    <div className="flex items-center gap-2">
                      <Button
                        type="button"
                        size="sm"
                        variant="destructive"
                        disabled={
                          updatingParagraphIdx !== null ||
                          data.paragraphs.filter((p) => !p.removed).length <= 1
                        }
                        onClick={() => handleParagraphToggle(stagedRemoveIdx, true)}
                      >
                        Confirm remove
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        onClick={() => setStagedRemoveIdx(null)}
                      >
                        Dismiss
                      </Button>
                    </div>
                  </AlertDescription>
                </Alert>
              )}

            <div className="space-y-2">
              {data.paragraphs.map((para) => {
                const activeCount = data.paragraphs!.filter((p) => !p.removed).length;
                const isBusy = updatingParagraphIdx === para.index;
                const disableRemove = !para.removed && activeCount <= 1;
                return (
                  <div
                    key={para.index}
                    className={`flex items-start justify-between gap-3 rounded-md border p-3 text-sm ${
                      para.removed
                        ? "border-border/60 bg-muted/40 text-muted-foreground"
                        : stagedRemoveIdx === para.index
                        ? "border-amber-500/50 bg-background"
                        : "border-border bg-background"
                    }`}
                  >
                    <p
                      className={`whitespace-pre-wrap leading-relaxed ${
                        para.removed ? "line-through opacity-75" : ""
                      }`}
                    >
                      {para.text}
                    </p>
                    <Button
                      type="button"
                      variant={para.removed ? "outline" : "ghost"}
                      size="sm"
                      className="shrink-0"
                      disabled={updatingParagraphIdx !== null || submittingDecision !== null || disableRemove}
                      onClick={() => handleParagraphToggle(para.index, para.removed ? false : true)}
                    >
                      {isBusy ? (
                        <Loader2 className="size-3.5 animate-spin" />
                      ) : para.removed ? (
                        <>
                          <RotateCcw className="size-3.5 mr-1.5" />
                          Restore
                        </>
                      ) : (
                        <>
                          <Trash2 className="size-3.5 mr-1.5" />
                          Remove
                        </>
                      )}
                    </Button>
                  </div>
                );
              })}
            </div>
          </section>
        )}

        {/* Action buttons */}
        {state === "pending" && (
          <div className="flex items-center justify-end gap-3 pt-4 border-t border-border">
            <Button
              type="button"
              variant="outline"
              size="default"
              onClick={() => handleDecision("rejected")}
              disabled={submittingDecision !== null}
            >
              {submittingDecision === "rejected" ? (
                <>
                  <Loader2 className="size-4 animate-spin mr-2" />
                  <span>Rejecting...</span>
                </>
              ) : (
                "Reject"
              )}
            </Button>

            <Button
              type="button"
              size="default"
              onClick={() => handleDecision("approved")}
              disabled={submittingDecision !== null}
            >
              {submittingDecision === "approved" ? (
                <>
                  <Loader2 className="size-4 animate-spin mr-2" />
                  <span>Approving...</span>
                </>
              ) : (
                "Approve"
              )}
            </Button>
          </div>
        )}
      </main>
    </div>
  );
}
