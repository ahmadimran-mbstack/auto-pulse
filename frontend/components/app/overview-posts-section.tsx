"use client";

import * as React from "react";
import Link from "next/link";
import {
  CheckCircle2,
  Clock,
  FileText,
  Link2,
  Loader2,
  PenLine,
} from "lucide-react";
import { PostThumbnail } from "@/components/app/PostThumbnail";
import { StatusBadge } from "@/components/app/StatusBadge";
import { StatusRing } from "@/components/app/status-ring";
import { Button } from "@/components/ui/button";
import { formatRunDate } from "@/lib/posts";
import { cn } from "@/lib/utils";
import type { PostListItem, PostStatus } from "@/types/posts";

export type OverviewPostsFilterTab = "all" | "published" | "drafts" | "expired";

interface OverviewPostsSectionProps {
  posts: PostListItem[];
  viewMode: "grid" | "list";
  brandPrimaryHex?: string | null;
  hasNextPage?: boolean;
  isFetchingNextPage?: boolean;
  onLoadMore?: () => void;
  toolsSlot?: React.ReactNode;
}

const DRAFT_STATUSES = new Set<PostStatus>([
  "draft",
  "awaiting_approval",
  "approved",
  "publishing",
]);

function matchesTab(status: PostStatus, tab: OverviewPostsFilterTab): boolean {
  switch (tab) {
    case "published":
      return status === "published";
    case "drafts":
      return DRAFT_STATUSES.has(status);
    case "expired":
      return status === "expired";
    case "all":
    default:
      return true;
  }
}

const TAB_CONFIG: { id: OverviewPostsFilterTab; label: string }[] = [
  { id: "all", label: "All" },
  { id: "published", label: "Published" },
  { id: "drafts", label: "Drafts" },
  { id: "expired", label: "Expired" },
];

const EMPTY_TAB_STATE: Record<
  OverviewPostsFilterTab,
  { icon: typeof FileText; title: string; subtitle: string }
> = {
  all: {
    icon: FileText,
    title: "No posts matching your filters",
    subtitle: "Try clearing your search or switching the date or status filter.",
  },
  published: {
    icon: CheckCircle2,
    title: "No published posts",
    subtitle: "Published LinkedIn posts matching your filters will appear here.",
  },
  drafts: {
    icon: PenLine,
    title: "No drafts right now",
    subtitle: "Generated drafts and posts awaiting approval will show up here.",
  },
  expired: {
    icon: Clock,
    title: "No expired posts",
    subtitle: "Posts whose approval window passed without publishing appear here.",
  },
};

// Calculates relative time strings like "1d ago" or falls back to short dates like "Oct 22"
function formatRelativeTime(dateStr: string): string {
  if (!dateStr) return "";
  const postDate = new Date(dateStr);
  if (isNaN(postDate.getTime())) return dateStr;

  const now = new Date();
  const diffMs = now.getTime() - postDate.getTime();
  const diffDays = Math.floor(diffMs / (1000 * 60 * 60 * 24));

  if (diffDays <= 0) {
    const diffHours = Math.floor(diffMs / (1000 * 60 * 60));
    if (diffHours <= 0) return "just now";
    return `${diffHours}h ago`;
  }
  if (diffDays <= 7) {
    return `${diffDays}d ago`;
  }
  return postDate.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

export function OverviewPostsSection({
  posts,
  viewMode,
  brandPrimaryHex,
  hasNextPage,
  isFetchingNextPage,
  onLoadMore,
  toolsSlot,
}: OverviewPostsSectionProps) {
  const [activeTab, setActiveTab] = React.useState<OverviewPostsFilterTab>("all");
  const tabRefs = React.useRef<(HTMLButtonElement | null)[]>([]);
  const [indicator, setIndicator] = React.useState<{ left: number; width: number }>({
    left: 0,
    width: 0,
  });

  const counts = React.useMemo(() => {
    let published = 0;
    let drafts = 0;
    let expired = 0;
    for (const p of posts) {
      if (matchesTab(p.status, "published")) published += 1;
      if (matchesTab(p.status, "drafts")) drafts += 1;
      if (matchesTab(p.status, "expired")) expired += 1;
    }
    return {
      all: posts.length,
      published,
      drafts,
      expired,
    };
  }, [posts]);

  const tabPosts = React.useMemo(
    () => posts.filter((p) => matchesTab(p.status, activeTab)),
    [posts, activeTab]
  );

  const updateIndicator = React.useCallback(() => {
    const idx = TAB_CONFIG.findIndex((t) => t.id === activeTab);
    const el = tabRefs.current[idx];
    if (el) {
      setIndicator({ left: el.offsetLeft, width: el.offsetWidth });
    }
  }, [activeTab]);

  React.useLayoutEffect(() => {
    updateIndicator();
  }, [updateIndicator, counts]);

  React.useEffect(() => {
    window.addEventListener("resize", updateIndicator);
    return () => window.removeEventListener("resize", updateIndicator);
  }, [updateIndicator]);

  const handleTabKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>, idx: number) => {
    let nextIdx: number | null = null;
    if (e.key === "ArrowRight") nextIdx = (idx + 1) % TAB_CONFIG.length;
    else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + TAB_CONFIG.length) % TAB_CONFIG.length;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = TAB_CONFIG.length - 1;

    if (nextIdx !== null) {
      e.preventDefault();
      setActiveTab(TAB_CONFIG[nextIdx].id);
      tabRefs.current[nextIdx]?.focus();
    }
  };

  const emptyState = EMPTY_TAB_STATE[activeTab];
  const EmptyIcon = emptyState.icon;

  return (
    <section aria-labelledby="overview-posts-heading" className="space-y-4 w-full min-w-0">
      {/* Header: Title on left, Segmented Filter Tabs on right */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <h2
          id="overview-posts-heading"
          className="font-sans text-base font-semibold tracking-tight text-foreground"
        >
          Posts / Drafts
        </h2>

        <div
          role="tablist"
          aria-label="Filter posts by status"
          className="relative inline-flex items-center rounded-lg border border-border bg-muted/60 p-1 self-start sm:self-auto max-w-full overflow-x-auto"
        >
          {indicator.width > 0 && (
            <span
              aria-hidden="true"
              className="absolute top-1 bottom-1 rounded-md bg-card border border-border shadow-2xs transition-all duration-200 ease-out motion-reduce:transition-none"
              style={{ left: indicator.left, width: indicator.width }}
            />
          )}
          {TAB_CONFIG.map((tab, idx) => {
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                ref={(el) => {
                  tabRefs.current[idx] = el;
                }}
                type="button"
                role="tab"
                id={`posts-tab-${tab.id}`}
                aria-selected={isActive}
                aria-controls="overview-posts-panel"
                tabIndex={isActive ? 0 : -1}
                onClick={() => setActiveTab(tab.id)}
                onKeyDown={(e) => handleTabKeyDown(e, idx)}
                className={cn(
                  "relative z-10 inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium whitespace-nowrap transition-colors duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  isActive
                    ? "text-foreground"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                <span>{tab.label}</span>
                <span
                  className={cn(
                    "inline-flex min-w-4 h-4 items-center justify-center rounded-full px-1 text-[10px] tabular-nums",
                    isActive
                      ? "bg-primary/10 text-primary"
                      : "bg-background/60 text-muted-foreground"
                  )}
                >
                  {counts[tab.id]}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {toolsSlot}

      <div
        id="overview-posts-panel"
        role="tabpanel"
        aria-labelledby={`posts-tab-${activeTab}`}
        className="space-y-4"
      >
        {tabPosts.length === 0 ? (
          <div
            data-slot="card"
            className="min-h-[168px] rounded-xl border border-card-border bg-card p-8 flex flex-col items-center justify-center text-center motion-safe:animate-in motion-safe:fade-in-0 motion-safe:duration-200"
          >
            <div className="flex size-9 items-center justify-center rounded-lg border border-border bg-muted/50 text-muted-foreground mb-2.5">
              <EmptyIcon className="size-4" strokeWidth={1.75} aria-hidden="true" />
            </div>
            <p className="text-sm font-medium text-foreground">{emptyState.title}</p>
            <p className="text-xs text-muted-foreground mt-1 max-w-sm">
              {emptyState.subtitle}
            </p>
          </div>
        ) : viewMode === "grid" ? (
          // Grid view: 2 columns on large screens, 1 on mobile
          <div
            key={`grid-${activeTab}`}
            className="grid grid-cols-1 lg:grid-cols-2 gap-4 w-full min-w-0"
          >
            {tabPosts.map((post, idx) => {
              const relTime = formatRelativeTime(post.created_at || post.run_date);
              const runDateFormatted = formatRunDate(post.run_date);

              return (
                <Link
                  key={post.id}
                  href={`/app/posts/${post.id}`}
                  data-slot="card"
                  style={{ animationDelay: `${Math.min(idx * 35, 210)}ms` }}
                  className="group block rounded-xl border border-card-border bg-card p-4 transition-all duration-200 hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring w-full min-w-0 overflow-hidden motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-bottom-1 motion-safe:fill-mode-both"
                >
                  {/* Top row: Avatar, Title, Run date, and StatusBadge + StatusRing */}
                  <div className="flex items-start sm:items-center justify-between gap-3 w-full min-w-0">
                    <div className="flex items-center gap-3 min-w-0 flex-1">
                      <div
                        style={{ backgroundColor: brandPrimaryHex || "var(--muted)" }}
                        className="size-8 shrink-0 rounded-lg overflow-hidden border border-border flex items-center justify-center text-xs font-semibold text-foreground"
                      >
                        <PostThumbnail
                          postId={post.id}
                          alt={post.image_alt_text || post.topic_title}
                          imageUrl={post.thumb_url || post.image_url}
                          imageStatus={post.image_status}
                          className="size-full object-cover rounded-lg"
                        />
                      </div>

                      <div className="min-w-0 flex-1">
                        <h4 className="font-sans text-sm font-semibold tracking-tight text-foreground truncate group-hover:underline">
                          {post.topic_title}
                        </h4>
                        <p className="text-xs text-muted-foreground truncate">
                          {runDateFormatted}
                        </p>
                      </div>
                    </div>

                    <div className="flex items-center gap-2 shrink-0 self-start sm:self-auto">
                      <StatusBadge status={post.status} />
                      <StatusRing status={post.status} size={28} />
                    </div>
                  </div>

                  {/* Caption preview line */}
                  <div className="mt-3 flex items-start gap-2 text-xs text-foreground w-full min-w-0">
                    <FileText className="size-3.5 shrink-0 text-muted-foreground mt-0.5" />
                    <span className="line-clamp-2 min-w-0 flex-1 leading-relaxed">
                      {post.caption_preview || "No caption preview available"}
                    </span>
                  </div>

                  {/* Meta line */}
                  <div className="mt-2 flex items-center gap-1.5 text-xs text-muted-foreground w-full min-w-0 truncate">
                    <Link2 className="size-3 shrink-0" />
                    <span className="truncate">AutoPulse · {relTime}</span>
                  </div>
                </Link>
              );
            })}
          </div>
        ) : (
          // List view: single-column compact rows
          <div key={`list-${activeTab}`} className="space-y-2 w-full min-w-0">
            {tabPosts.map((post, idx) => {
              const relTime = formatRelativeTime(post.created_at || post.run_date);

              return (
                <Link
                  key={post.id}
                  href={`/app/posts/${post.id}`}
                  data-slot="card"
                  style={{ animationDelay: `${Math.min(idx * 25, 175)}ms` }}
                  className="flex min-h-12 items-center justify-between px-3.5 py-2 rounded-xl border border-card-border bg-card transition-all duration-200 hover:border-primary/40 hover:bg-accent/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring w-full min-w-0 overflow-hidden motion-safe:animate-in motion-safe:fade-in-0 motion-safe:fill-mode-both"
                >
                  <div className="flex items-center gap-3 min-w-0 flex-1 pr-3">
                    <div
                      style={{ backgroundColor: brandPrimaryHex || "var(--muted)" }}
                      className="size-6 shrink-0 rounded-md overflow-hidden border border-border"
                    >
                      <PostThumbnail
                        postId={post.id}
                        alt={post.image_alt_text || post.topic_title}
                        imageUrl={post.thumb_url || post.image_url}
                        imageStatus={post.image_status}
                        className="size-full object-cover rounded-md"
                      />
                    </div>
                    <span className="text-sm font-semibold text-foreground truncate min-w-0 flex-1">
                      {post.topic_title}
                    </span>
                    <span className="text-xs text-muted-foreground shrink-0 hidden sm:inline">
                      {relTime}
                    </span>
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    <StatusBadge status={post.status} />
                    <StatusRing status={post.status} size={28} />
                  </div>
                </Link>
              );
            })}
          </div>
        )}

        {/* Load more button while next cursor exists */}
        {hasNextPage && onLoadMore && (
          <div className="pt-2 text-center">
            <Button
              type="button"
              variant="ghost"
              onClick={onLoadMore}
              disabled={isFetchingNextPage}
              className="h-9 px-4 text-sm font-medium text-foreground hover:bg-accent"
            >
              {isFetchingNextPage ? (
                <Loader2 className="size-4 animate-spin mr-2" />
              ) : null}
              Load more
            </Button>
          </div>
        )}
      </div>
    </section>
  );
}
