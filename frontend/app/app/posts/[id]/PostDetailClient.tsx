"use client";

import * as React from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import {
  ArrowLeftIcon,
  ExternalLinkIcon,
  Loader2Icon,
  AlertCircleIcon,
  CheckCircle2Icon,
  HelpCircleIcon,
  SendIcon,
  SquarePenIcon,
  Trash2Icon,
} from "lucide-react";
import { FaLinkedin } from "react-icons/fa6";
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from "@/components/ui/breadcrumb";
import { PageHeader } from "@/components/app/PageHeader";
import { PostDecisionBadge } from "@/components/app/PostDecisionBadge";
import { PostTraceSheet } from "@/components/app/PostTraceSheet";
import { Badge } from "@/components/ui/badge";
import { PostPreview } from "@/app/components/PostPreview";
import { PlatformLabel } from "@/components/app/PlatformLabel";
import { PostDetailSkeleton } from "@/components/app/PostDetailSkeleton";
import { ErrorState } from "@/components/app/ErrorState";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useUser } from "@/components/providers/user-provider";
import { fetchPostImageFileBlob } from "@/lib/api";
import {
  usePostDetailQuery,
  useSubmitDecisionMutation,
  useRetryPublicationMutation,
  useDeletePostMutation,
} from "@/lib/queries";
import { ApiClientError } from "@/lib/api";
import {
  formatRunDate,
  formatDecisionDeadline,
  getPublicationErrorInfo,
} from "@/lib/posts";
import { cn } from "@/lib/utils";
import { exportProfileCard, fetchProfileCardPreview } from "@/lib/api";
import { getStatusBannerStyle } from "@/components/app/StatusBadge";
import { PublishDraftDialog } from "@/components/app/PublishDraftDialog";
import { DeletePostDialog } from "@/components/app/DeletePostDialog";

interface PostDetailClientProps {
  id: string;
}

// Extracts clean hostname without leading www
function extractHostname(urlStr: string): string {
  try {
    const parsed = new URL(urlStr);
    return parsed.hostname.replace(/^www\./, "");
  } catch {
    return urlStr;
  }
}

export function PostDetailClient({ id }: PostDetailClientProps) {
  const router = useRouter();
  const { user } = useUser();

  // Load post details and 480px branded image in parallel
  const {
    data: post,
    isLoading: postLoading,
    isError: postError,
    error,
    refetch,
  } = usePostDetailQuery(user.id, id);

  const hasGeneratedImage =
    Boolean(post?.image_url) ||
    post?.image_status === "ready" ||
    post?.image_status === "fallback_layout";
  const hasImage = hasGeneratedImage;

  const [blobImageUrl, setBlobImageUrl] = React.useState<string | null>(null);
  const [imageError, setImageError] = React.useState(false);

  const shouldFetchImage = Boolean(post && hasGeneratedImage && !post.image_url);
  const imageLoading = shouldFetchImage && !blobImageUrl && !imageError;

  const isProfileCard = post?.image_kind === "profile_card";
  const [exportPreset, setExportPreset] = React.useState<"linkedin_4x5" | "linkedin_square">("linkedin_4x5");
  const [previewUrl, setPreviewUrl] = React.useState<string | null>(null);
  const [previewLoading, setPreviewLoading] = React.useState(false);
  const [previewError, setPreviewError] = React.useState(false);
  const [exporting, setExporting] = React.useState(false);
  const [showExportConfirm, setShowExportConfirm] = React.useState(false);
  const [exportPermission, setExportPermission] = React.useState(false);
  const [showFeedPreview, setShowFeedPreview] = React.useState(false);

  React.useEffect(() => {
    if (!isProfileCard || !post) return;
    let active = true;
    let objUrl: string | null = null;
    const timer = window.setTimeout(() => {
      if (!active) return;
      setPreviewLoading(true);
      setPreviewError(false);
      void fetchProfileCardPreview(post.id, exportPreset)
        .then((blob) => {
          if (!active) return;
          objUrl = URL.createObjectURL(blob);
          setPreviewUrl(objUrl);
        })
        .catch(() => {
          if (active) setPreviewError(true);
        })
        .finally(() => {
          if (active) setPreviewLoading(false);
        });
    }, 0);
    return () => {
      active = false;
      window.clearTimeout(timer);
      if (objUrl) URL.revokeObjectURL(objUrl);
    };
  }, [isProfileCard, post?.id, exportPreset, post]);
  React.useEffect(() => {
    if (!shouldFetchImage) return;

    let active = true;
    let createdUrl: string | null = null;

    fetchPostImageFileBlob(id)
      .then((blob) => {
        if (!active) return;
        createdUrl = URL.createObjectURL(blob);
        setBlobImageUrl(createdUrl);
      })
      .catch(() => {
        if (!active) return;
        setImageError(true);
      });

    return () => {
      active = false;
      if (createdUrl) URL.revokeObjectURL(createdUrl);
    };
  }, [shouldFetchImage, id]);
  const imageUrl = post?.image_url || blobImageUrl;

  // Mutations
  const decisionMutation = useSubmitDecisionMutation(user.id);
  const retryMutation = useRetryPublicationMutation(user.id);
  const deleteMutation = useDeletePostMutation(user.id);

  // Modal state for outcome_unknown retry confirmation, draft publish & delete
  const [showConfirmModal, setShowConfirmModal] = React.useState(false);
  const [confirmedNotPosted, setConfirmedNotPosted] = React.useState(false);
  const [showTrace, setShowTrace] = React.useState(false);
  const [showPublishDialog, setShowPublishDialog] = React.useState(false);
  const [isPostingNow, setIsPostingNow] = React.useState(false);
  const [showDeleteDialog, setShowDeleteDialog] = React.useState(false);

  // Poll post data every 10 seconds while status is "publishing"
  React.useEffect(() => {
    if (post?.status !== "publishing") return;

    const intervalId = setInterval(() => {
      refetch();
    }, 10_000);

    return () => {
      clearInterval(intervalId);
    };
  }, [post?.status, refetch]);

  if (postLoading) {
    return <PostDetailSkeleton />;
  }

  if (postError || !post) {
    const isNotFound = error instanceof ApiClientError && error.status === 404;
    return (
      <div className="flex min-h-[calc(100dvh-3.5rem)] w-full max-w-lg mx-auto flex-col items-center justify-center space-y-4 p-6 md:p-8">
        <ErrorState
          title={isNotFound ? "Post not found" : "Something went wrong"}
          message={
            isNotFound
              ? "This post does not exist or may have been deleted."
              : error instanceof Error
                ? error.message
                : "We could not load this post."
          }
          onRetry={isNotFound ? undefined : () => refetch()}
        />
        <div>
          <Button asChild variant="outline" size="sm">
            <Link href="/app/posts">Back to posts</Link>
          </Button>
        </div>
      </div>
    );
  }

  // Handle post decision (approve or reject)
  const handleDecision = async (decision: "approved" | "rejected") => {
    try {
      await decisionMutation.mutateAsync({ id, decision });
      toast.success(
        decision === "approved"
          ? "Draft approved for scheduled publishing."
          : "Draft rejected."
      );
      await refetch();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : "Failed to record decision."
      );
    }
  };

  // Handle simple retry
  const handleSimpleRetry = async () => {
    try {
      await retryMutation.mutateAsync({ id, confirmNotPosted: false });
      toast.success("Publication retry initiated.");
      await refetch();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : "Failed to retry publishing."
      );
    }
  };

  // Handle confirmed retry for outcome_unknown
  const handleConfirmedRetry = async () => {
    try {
      await retryMutation.mutateAsync({ id, confirmNotPosted: true });
      setShowConfirmModal(false);
      setConfirmedNotPosted(false);
      toast.success("Publication retry initiated.");
      await refetch();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : "Failed to retry publishing."
      );
    }
  };

  const linkedInPublication =
    post.publications?.find((p) => p.platform === "linkedin") ||
    post.publications?.[0];
  const pubErrorInfo = getPublicationErrorInfo(linkedInPublication?.error_code);
  const formattedPublishAt = formatDecisionDeadline(post.publish_at);
  const formattedDeadline = formatDecisionDeadline(
    post.publish_at || post.approval?.expires_at
  );
  const bannerStyle = getStatusBannerStyle(post.status);

  return (
    <div className="p-4 sm:p-6 md:p-8 space-y-6 max-w-5xl mx-auto">
      {/* Back to posts button */}
      <div>
        <Button asChild variant="ghost" size="sm" className="-ml-2 text-muted-foreground hover:text-foreground">
          <Link href="/app/posts">
            <ArrowLeftIcon className="size-4 mr-1.5" />
            Back to posts
          </Link>
        </Button>
      </div>

      {/* Breadcrumb navigation */}
      <Breadcrumb>
        <BreadcrumbList>
          <BreadcrumbItem>
            <BreadcrumbLink href="/app/posts">Posts</BreadcrumbLink>
          </BreadcrumbItem>
          <BreadcrumbSeparator />
          <BreadcrumbItem>
            <BreadcrumbPage className="truncate max-w-xs sm:max-w-md">
              {post.topic_title}
            </BreadcrumbPage>
          </BreadcrumbItem>
        </BreadcrumbList>
      </Breadcrumb>

      {/* Page Header */}
      <PageHeader
        title={post.topic_title}
        description={`Draft prepared for ${formatRunDate(post.run_date)}`}
        actions={
          <div className="flex items-center gap-2 flex-wrap">
            {post.ai_score !== null && post.ai_score !== undefined && (
              <Badge variant="secondary" className="font-normal text-xs">
                AI-slop check {post.ai_score} / 100
              </Badge>
            )}
            {post.needs_review && (
              <Badge variant="outline" className="font-normal text-xs">
                Needs review
              </Badge>
            )}
            <Button
              variant="outline"
              size="sm"
              onClick={() => setShowTrace(true)}
              className="gap-1.5 h-8 text-xs"
            >
              <HelpCircleIcon className="size-3.5" />
              <span>How this was written</span>
            </Button>
            <PostDecisionBadge post={post} layout="horizontal" />
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={post.status === "publishing" || deleteMutation.isPending}
              onClick={() => setShowDeleteDialog(true)}
              title={post.status === "publishing" ? "Being published right now" : "Delete post"}
              className="gap-1.5 h-8 text-xs text-destructive hover:text-destructive border-destructive/30 hover:bg-destructive/10"
            >
              <Trash2Icon className="size-3.5" />
              <span>Delete</span>
            </Button>
          </div>
        }
      />

      {/* Status Alert Section positioned prominently */}
      {post.status === "draft" && (
        <Alert
          variant={bannerStyle.alertVariant}
          className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 px-4 py-3"
        >
          <div className="flex items-start gap-3 min-w-0">
            <SendIcon className={cn("size-4 shrink-0 mt-0.5", bannerStyle.iconClass)} />
            <div className="space-y-0.5 min-w-0">
              <AlertTitle className={bannerStyle.textClass}>Draft ready</AlertTitle>
              <AlertDescription className={cn("text-xs", bannerStyle.descClass)}>
                This draft is ready to publish to LinkedIn whenever you are.
              </AlertDescription>
            </div>
          </div>
          <div className="flex items-center gap-2 flex-wrap shrink-0 self-start sm:self-center">
            <Button
              type="button"
              variant="outline"
              disabled={isPostingNow}
              onClick={() => router.push(`/app/playground?tab=composer&fromPost=${encodeURIComponent(post.id)}`)}
              className="h-9 px-3.5 text-sm font-medium rounded-md gap-2"
            >
              <SquarePenIcon className="size-4 shrink-0" />
              <span>Send to composer</span>
            </Button>
            <Button
              type="button"
              onClick={() => setShowPublishDialog(true)}
              disabled={isPostingNow}
              className="h-9 px-4 text-sm font-medium rounded-md gap-2 border-0 bg-amber-500 text-amber-950 hover:bg-amber-400 disabled:opacity-70 disabled:cursor-not-allowed"
            >
              {isPostingNow ? (
                <>
                  <Loader2Icon className="size-4 shrink-0 animate-spin" />
                  <span>Posting...</span>
                </>
              ) : (
                <>
                  <SendIcon className="size-4 shrink-0" />
                  <span>Post now</span>
                </>
              )}
            </Button>
          </div>
        </Alert>
      )}

      {post.status === "awaiting_approval" && (
        <Alert
          variant={bannerStyle.alertVariant}
          className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 px-4 py-3"
        >
          <div className="flex items-start gap-3 min-w-0">
            <AlertCircleIcon className={cn("size-4 shrink-0 mt-0.5", bannerStyle.iconClass)} />
            <div className="space-y-0.5 min-w-0">
              <AlertTitle className={bannerStyle.textClass}>
                Awaiting your approval
              </AlertTitle>
              <AlertDescription className={cn("text-xs", bannerStyle.descClass)}>
                {formattedDeadline
                  ? `Please review and decide before ${formattedDeadline}.`
                  : "Please review and decide on this draft."}
              </AlertDescription>
            </div>
          </div>
          <div className="flex items-center gap-2 shrink-0 self-start sm:self-center">
            <Button
              variant="outline"
              size="sm"
              onClick={() => handleDecision("rejected")}
              disabled={decisionMutation.isPending}
            >
              {decisionMutation.isPending &&
                decisionMutation.variables?.decision === "rejected" ? (
                <Loader2Icon className="size-3.5 animate-spin mr-1" />
              ) : null}
              <span>Reject</span>
            </Button>
            <Button
              size="sm"
              variant="default"
              onClick={() => handleDecision("approved")}
              disabled={decisionMutation.isPending}
            >
              {decisionMutation.isPending &&
                decisionMutation.variables?.decision === "approved" ? (
                <Loader2Icon className="size-3.5 animate-spin mr-1" />
              ) : null}
              <span>Approve</span>
            </Button>
          </div>
        </Alert>
      )}

      {post.status === "approved" && (
        <Alert
          variant={bannerStyle.alertVariant}
          className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 px-4 py-3"
        >
          <div className="flex items-start gap-3 min-w-0">
            <CheckCircle2Icon className={cn("size-4 shrink-0 mt-0.5", bannerStyle.iconClass)} />
            <div className="space-y-0.5 min-w-0">
              <AlertTitle className={cn("font-medium flex items-center gap-1.5", bannerStyle.textClass)}>
                <span>Approved</span>
                {post.approval?.channel && (
                  <span className={cn("text-xs font-normal opacity-80", bannerStyle.textClass)}>
                    via {post.approval.channel === "slack" ? "Slack" : "Email"}
                  </span>
                )}
              </AlertTitle>
              <AlertDescription className={cn("text-xs", bannerStyle.descClass)}>
                This post will be published around {formattedPublishAt || "the scheduled time"}.
              </AlertDescription>
            </div>
          </div>
        </Alert>
      )}

      {post.status === "publishing" && (
        <Alert
          variant={bannerStyle.alertVariant}
          className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 px-4 py-3"
        >
          <div className="flex items-start gap-3 min-w-0">
            <Loader2Icon className={cn("size-4 shrink-0 mt-0.5 animate-spin", bannerStyle.iconClass)} />
            <div className="space-y-0.5 min-w-0">
              <AlertTitle className={bannerStyle.textClass}>Publishing in progress</AlertTitle>
              <AlertDescription className={cn("text-xs flex flex-wrap items-center gap-1", bannerStyle.descClass)}>
                <span>Delivering post to</span>
                <PlatformLabel platform="linkedin" size="xs" />
                <span>. This page will update automatically when complete.</span>
              </AlertDescription>
            </div>
          </div>
        </Alert>
      )}

      {post.status === "published" && (
        <Alert
          variant={bannerStyle.alertVariant}
          className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 px-4 py-3"
        >
          <div className="flex items-start gap-3 min-w-0">
            <CheckCircle2Icon className={cn("size-4 shrink-0 mt-0.5", bannerStyle.iconClass)} />
            <div className="space-y-0.5 min-w-0">
              <AlertTitle className={cn("inline-flex items-center gap-1.5", bannerStyle.textClass)}>
                <span>Published to</span>
                <PlatformLabel platform="linkedin" size="sm" />
              </AlertTitle>
              <AlertDescription className={cn("text-xs", bannerStyle.descClass)}>
                Successfully delivered to your profile.
              </AlertDescription>
            </div>
          </div>
          {linkedInPublication?.external_url && (
            <div className="shrink-0 self-start sm:self-center">
              <Button
                asChild
                variant="outline"
                className="h-9 px-4 text-sm font-medium rounded-md gap-2 bg-green-50 border-green-600/30 text-green-700 hover:bg-green-100 hover:text-green-700 dark:bg-green-500/10 dark:border-green-500/30 dark:text-green-400 dark:hover:bg-green-500/20 dark:hover:text-green-400"
              >
                <a
                  href={linkedInPublication.external_url}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  <FaLinkedin className="size-4 shrink-0" aria-hidden="true" />
                  <span>View on LinkedIn</span>
                  <ExternalLinkIcon className="size-4 shrink-0" aria-hidden="true" />
                </a>
              </Button>
            </div>
          )}
        </Alert>
      )}

      {post.status === "rejected" && (
        <Alert
          variant={bannerStyle.alertVariant}
          className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 px-4 py-3"
        >
          <div className="flex items-start gap-3 min-w-0">
            <AlertCircleIcon className={cn("size-4 shrink-0 mt-0.5", bannerStyle.iconClass)} />
            <div className="space-y-0.5 min-w-0">
              <AlertTitle className={bannerStyle.textClass}>Rejected</AlertTitle>
              <AlertDescription className={cn("text-xs", bannerStyle.descClass)}>
                This draft was rejected and will not be published.
              </AlertDescription>
            </div>
          </div>
        </Alert>
      )}

      {post.status === "expired" && (
        <Alert
          variant={bannerStyle.alertVariant}
          className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 px-4 py-3"
        >
          <div className="flex items-start gap-3 min-w-0">
            <AlertCircleIcon className={cn("size-4 shrink-0 mt-0.5", bannerStyle.iconClass)} />
            <div className="space-y-0.5 min-w-0">
              <AlertTitle className={bannerStyle.textClass}>Expired</AlertTitle>
              <AlertDescription className={cn("text-xs", bannerStyle.descClass)}>
                This draft passed its review deadline before approval. Nothing was published.
              </AlertDescription>
            </div>
          </div>
        </Alert>
      )}

      {post.status === "failed" && (
        <Alert
          variant={bannerStyle.alertVariant}
          className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 px-4 py-3"
        >
          <div className="flex items-start gap-3 min-w-0">
            <AlertCircleIcon className={cn("size-4 shrink-0 mt-0.5", bannerStyle.iconClass)} />
            <div className="space-y-0.5 min-w-0">
              <AlertTitle className={bannerStyle.textClass}>Publishing failed</AlertTitle>
              <AlertDescription className={cn("text-xs", bannerStyle.descClass)}>
                {pubErrorInfo.message}
              </AlertDescription>
            </div>
          </div>
          {(pubErrorInfo.action === "reconnect" ||
            pubErrorInfo.action === "confirm_retry" ||
            pubErrorInfo.action === "retry") && (
            <div className="shrink-0 self-start sm:self-center">
              {pubErrorInfo.action === "reconnect" && (
                <Button asChild size="sm" variant="outline">
                  <Link href="/app/connections" className="inline-flex items-center gap-1">
                    <span>Reconnect</span>
                    <PlatformLabel platform="linkedin" size="xs" />
                  </Link>
                </Button>
              )}
              {pubErrorInfo.action === "confirm_retry" && (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => setShowConfirmModal(true)}
                >
                  Retry
                </Button>
              )}
              {pubErrorInfo.action === "retry" && (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={handleSimpleRetry}
                  disabled={retryMutation.isPending}
                >
                  {retryMutation.isPending ? "Retrying..." : "Retry publishing"}
                </Button>
              )}
            </div>
          )}
        </Alert>
      )}

      {/* Two-column layout: PostPreview on left, Based on sources on right */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-8 items-start">
        {/* Left Column: PostPreview */}
        <div className="lg:col-span-7 space-y-4">
          <PostPreview
            imageAlt={post.image_alt_text || post.topic_title}
            caption={post.caption}
            hashtags={post.hashtags}
            imageUrl={isProfileCard ? previewUrl : hasImage ? imageUrl : null}
            imageLoading={isProfileCard ? previewLoading : hasImage ? imageLoading : false}
            imageError={isProfileCard ? previewError : hasImage ? imageError : false}
            aspect={isProfileCard && exportPreset === "linkedin_4x5" ? "4:5" : "square"}
          />

          {isProfileCard && (
            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="text-sm font-semibold text-foreground">LinkedIn export</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="flex flex-wrap gap-2">
                  <Button type="button" size="sm" variant={exportPreset === "linkedin_4x5" ? "default" : "outline"} onClick={() => setExportPreset("linkedin_4x5")}>LinkedIn post 4:5</Button>
                  <Button type="button" size="sm" variant={exportPreset === "linkedin_square" ? "default" : "outline"} onClick={() => setExportPreset("linkedin_square")}>LinkedIn square</Button>
                  <Button type="button" size="sm" variant={showFeedPreview ? "secondary" : "outline"} onClick={() => setShowFeedPreview((v) => !v)}>{showFeedPreview ? "Hide feed preview" : "Mobile feed preview"}</Button>
                </div>
                {post.profile_card?.low_resolution && (
                  <Alert variant="default" className="border-amber-500/30 bg-amber-500/10">
                    <AlertCircleIcon className="size-4 text-amber-500" />
                    <AlertDescription className="text-xs">Source photo is {post.profile_card.source_short_side_px}px on its short side. For sharp LinkedIn exports, use at least {post.profile_card.min_short_side_px}px.</AlertDescription>
                  </Alert>
                )}
                <div className="flex flex-wrap items-center gap-2">
                  <Button type="button" size="sm" onClick={() => { setExportPermission(false); setShowExportConfirm(true); }} disabled={exporting}>{exporting ? "Exporting..." : "Download PNG"}</Button>
                  <p className="text-xs text-muted-foreground">1080×{exportPreset === "linkedin_4x5" ? "1350" : "1080"} PNG, under 5 MB. Face untouched; only crop/background cleanup.</p>
                </div>
              </CardContent>
            </Card>
          )}

          {isProfileCard && showFeedPreview && (
            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="text-sm font-semibold text-foreground">LinkedIn mobile feed preview</CardTitle>
              </CardHeader>
              <CardContent>
                <div className="mx-auto w-full max-w-[375px] rounded-xl border border-border bg-background shadow-sm overflow-hidden">
                  <div className="flex items-center gap-3 p-3 border-b border-border/60">
                    <div className="size-10 rounded-full bg-muted flex items-center justify-center text-xs font-semibold text-muted-foreground">You</div>
                    <div className="min-w-0">
                      <p className="text-sm font-semibold truncate">Your profile</p>
                      <p className="text-[11px] text-muted-foreground truncate">Preview · Just now</p>
                    </div>
                  </div>
                  <div className="p-3 pb-2"><p className="text-[12px] leading-5 whitespace-pre-wrap line-clamp-3">{post.caption}</p></div>
                  <div className="w-full bg-black">
                    {previewUrl ? (
                      <img src={previewUrl} alt="LinkedIn feed preview" className={exportPreset === "linkedin_4x5" ? "w-full aspect-[4/5] object-cover" : "w-full aspect-square object-cover"} />
                    ) : (
                      <div className={exportPreset === "linkedin_4x5" ? "w-full aspect-[4/5] bg-muted" : "w-full aspect-square bg-muted"} />
                    )}
                  </div>
                  <div className="px-3 py-2 text-[11px] text-muted-foreground border-t border-border/60">Check that the face is visible and not covered by text.</div>
                </div>
              </CardContent>
            </Card>
          )}

          <Dialog open={showExportConfirm} onOpenChange={setShowExportConfirm}>
            <DialogContent>
              <DialogHeader>
                <DialogTitle>Export LinkedIn image</DialogTitle>
                <DialogDescription>This export uses your uploaded profile photo. The face will not be altered beyond cropping and background cleanup.</DialogDescription>
              </DialogHeader>
              <div className="space-y-3">
                <label className="flex items-start gap-2.5 text-sm">
                  <Checkbox checked={exportPermission} onCheckedChange={(v) => setExportPermission(v === true)} className="mt-0.5" />
                  <span>I own this photo or have permission to use it{post.image_kind === "profile_card" ? ", and I understand this image may be AI-generated." : "."}</span>
                </label>
                {post.profile_card?.low_resolution && (
                  <p className="text-xs text-amber-600">Warning: source photo is below 800px on its short side ({post.profile_card.source_short_side_px}px).</p>
                )}
                <p className="text-xs text-muted-foreground">Preset: {exportPreset === "linkedin_4x5" ? "LinkedIn post 4:5 (1080×1350)" : "LinkedIn square (1080×1080)"}.</p>
              </div>
              <DialogFooter>
                <Button type="button" variant="outline" onClick={() => setShowExportConfirm(false)}>Cancel</Button>
                <Button type="button" disabled={!exportPermission || exporting} onClick={async () => {
                  if (!post) return;
                  setExporting(true);
                  try {
                    const blob = await exportProfileCard(post.id, exportPreset);
                    const url = URL.createObjectURL(blob);
                    const a = document.createElement("a");
                    a.href = url;
                    a.download = `linkedin-${exportPreset === "linkedin_4x5" ? "4x5" : "square"}-${post.id}.png`;
                    document.body.appendChild(a);
                    a.click();
                    a.remove();
                    URL.revokeObjectURL(url);
                    setShowExportConfirm(false);
                    toast.success("Image exported");
                  } catch (err) {
                    toast.error(err instanceof Error ? err.message : "Export failed");
                  } finally {
                    setExporting(false);
                  }
                }}>{exporting ? "Exporting..." : "Confirm and download"}</Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>
        </div>

        {/* Right Column: "Based on" Sources */}
        <div className="lg:col-span-5 space-y-4">
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="text-sm font-semibold text-foreground">
                Based on sources
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              {/* Primary topic reference */}
              {post.topic_url && (
                <div className="space-y-1 pb-3 border-b border-border">
                  <span className="text-caption font-medium text-muted-foreground">
                    Primary trend
                  </span>
                  <p className="text-sm font-medium text-foreground">
                    {post.topic_title}
                  </p>
                  <a
                    href={post.topic_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 text-xs text-primary hover:underline"
                  >
                    <span>{extractHostname(post.topic_url)}</span>
                    <ExternalLinkIcon className="size-3" />
                  </a>
                </div>
              )}

              {/* Verified source references */}
              {post.sources && post.sources.length > 0 ? (
                <div className="space-y-3">
                  <span className="text-caption font-medium text-muted-foreground block">
                    Referenced articles
                  </span>
                  <div className="space-y-2">
                    {post.sources.map((src, i) => (
                      <div
                        key={i}
                        className="p-2.5 rounded-md border border-border bg-muted/30 space-y-1"
                      >
                        <p className="text-xs font-medium text-foreground line-clamp-2">
                          {src.title}
                        </p>
                        <div className="flex items-center justify-between text-caption text-muted-foreground pt-1">
                          <a
                            href={src.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-primary hover:underline inline-flex items-center gap-1"
                          >
                            <span>{extractHostname(src.url)}</span>
                            <ExternalLinkIcon className="size-3" />
                          </a>
                          {src.published_at && (
                            <span className="tabular-nums">
                              {formatRunDate(src.published_at)}
                            </span>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ) : (
                <p className="text-xs text-muted-foreground">
                  No additional external sources referenced for this draft.
                </p>
              )}
            </CardContent>
          </Card>
        </div>
      </div>

      {/* Confirmation Dialog for outcome_unknown retries */}
      <Dialog open={showConfirmModal} onOpenChange={setShowConfirmModal}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Confirm Retry Publication</DialogTitle>
            <DialogDescription>
              We were unable to confirm if this post was already published to LinkedIn. Check your profile before retrying to prevent duplicate posts.
            </DialogDescription>
          </DialogHeader>

          <div className="flex items-start gap-3 py-3">
            <Checkbox
              id="confirmNotPosted"
              checked={confirmedNotPosted}
              onCheckedChange={(checked) => setConfirmedNotPosted(!!checked)}
            />
            <label
              htmlFor="confirmNotPosted"
              className="text-xs text-muted-foreground leading-snug cursor-pointer select-none"
            >
              I verified that this post does not appear on my LinkedIn profile.
            </label>
          </div>

          <DialogFooter className="gap-2 sm:gap-0">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setShowConfirmModal(false)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              size="sm"
              disabled={!confirmedNotPosted || retryMutation.isPending}
              onClick={handleConfirmedRetry}
            >
              {retryMutation.isPending ? "Retrying..." : "Confirm and Retry"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* "How this was written" Sheet Panel */}
      <PostTraceSheet
        open={showTrace}
        onOpenChange={setShowTrace}
        userId={user.id}
        postId={post.id}
      />

      {/* Publish Draft Confirmation Dialog */}
      <PublishDraftDialog
        open={showPublishDialog}
        onOpenChange={setShowPublishDialog}
        userId={user.id}
        post={post}
        onPublished={() => refetch()}
        onPendingChange={setIsPostingNow}
      />

      {/* Delete Post Confirmation Dialog */}
      <DeletePostDialog
        open={showDeleteDialog}
        onOpenChange={setShowDeleteDialog}
        postTitle={post.topic_title || post.caption.split("\n")[0] || ""}
        isDeleting={deleteMutation.isPending}
        onConfirm={async () => {
          try {
            await deleteMutation.mutateAsync(post.id);
            setShowDeleteDialog(false);
            toast.success("Post deleted");
            router.push("/app/posts");
          } catch (err) {
            setShowDeleteDialog(false);
            toast.error(err instanceof Error ? err.message : "Could not delete post.");
          }
        }}
      />
    </div>
  );
}


